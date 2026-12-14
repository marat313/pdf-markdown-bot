import os, unittest, json
from unittest.mock import patch
from types import SimpleNamespace
import bot, cloud, uploads
from test_bot import document
from google.api_core.exceptions import NotFound, PreconditionFailed


class Bucket:
    def __init__(self):
        self.objects = {}

    def list_blobs(self, prefix):
        return [SimpleNamespace(name=k) for k in self.objects if k.startswith(prefix)]

    def blob(self, name):
        class Blob:
            def download_as_bytes(_):
                if name not in self.objects:
                    raise NotFound("missing")
                return self.objects[name]

            def upload_from_string(_, data, if_generation_match):
                if if_generation_match == 0 and name in self.objects:
                    raise PreconditionFailed("exists")
                self.objects[name] = data

            def delete(_):
                if name not in self.objects:
                    raise NotFound("missing")
                del self.objects[name]

        return Blob()


class GoogleTests(unittest.TestCase):
    def setUp(self):
        self.store = cloud.Store(Bucket())
        self.jobs = []
        self.g = cloud.Gateway(self.store, self.jobs.append)
        for ctx in (
            patch.dict(
                os.environ, BOT_TOKEN="fake", RENDER_EXTERNAL_URL="https://example.test"
            ),
            patch.object(bot, "TOKEN", "fake"),
            patch.object(bot, "OWNER", "42"),
            patch.object(bot, "gateway", self.g),
            patch.object(bot, "counts", dict(done=0, failed=0, pages=0)),
            patch.object(bot, "state", bot.DEFAULT.copy()),
            patch.object(bot, "last", None),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.token = self.g.issue(bot.DEFAULT)

    def test_cloud_upload(self):
        self.store.put("previous", [{"file_name": "old.pdf"}, bot.DEFAULT, [1]])
        data = document(12)
        with patch.object(uploads, "CHUNK", len(data) // 3 + 1):
            chunks = [
                data[i : i + uploads.CHUNK] for i in range(0, len(data), uploads.CHUNK)
            ]
            uid = cloud.sha("".join(map(cloud.sha, chunks)).encode())
            headers = {
                "X-Key": self.token,
                "X-Upload": uid,
                "X-Size": str(len(data)),
                "X-Name": "test.pdf",
            }

            def part(i, gate):
                return gate.upload(
                    dict(
                        headers,
                        **{
                            "X-Offset": str(i * uploads.CHUNK),
                            "X-Digest": cloud.sha(chunks[i]),
                        },
                    ),
                    chunks[i],
                )[0]

            self.assertEqual(part(0, self.g), 202)
            again = cloud.Gateway(self.store, self.jobs.append)
            self.assertEqual(part(2, again), 202)
            self.assertEqual(part(2, again), 202)
            self.assertEqual(part(1, again), 200)
            self.assertEqual(part(1, again), 200)
            self.assertEqual(len(self.jobs), 1)
            self.assertFalse(
                any(b"%PDF-" in x for x in self.store.bucket.objects.values())
            )
            with patch.object(bot, "api", return_value={"message_id": 1}) as api:
                for i in range(2):
                    cloud.worker(self.store, self.jobs[0])
            files = [
                c.kwargs["files"]["document"]
                for c in api.call_args_list
                if c.args[0] == "sendDocument"
            ]
            self.assertEqual(len(files), 1)
            self.assertEqual(files[0][0], "test.md")
            self.assertIn(b"Chapter 12", files[0][1])
            self.assertEqual(again.status(self.jobs[0])["end"], "ok")
            self.assertIsNone(self.store.get("previous"))
            self.assertFalse(
                any(
                    "/part/" in k or k.startswith("backup/")
                    for k in self.store.bucket.objects
                )
            )
            self.assertEqual(
                json.loads(
                    again.upload(dict(headers, **{"X-Action": "state"}), b"")[1]
                )["end"],
                "ok",
            )

    def test_auth(self):
        self.assertEqual(
            self.g.upload({"X-Key": "a" * 44, "X-Upload": "0" * 64}, b"")[0], 403
        )
        self.g.message(100, {"chat": {"id": 15, "type": "private"}, "text": "/large"})
        self.assertFalse(self.jobs)

    def test_small(self):
        message = {
            "chat": {"type": "private", "id": 42},
            "document": {"file_name": "a.pdf", "file_id": "f", "file_size": 1024},
        }
        with (
            patch.object(bot, "api", return_value={"message_id": 1}) as api,
            patch.object(bot, "fetch", return_value=document()),
        ):
            self.g.message(1, message)
            self.g.message(1, message)
            cloud.worker(self.store, self.jobs[0])
            self.g.message(1, message)
            self.assertEqual(len(self.jobs), 1)
            self.assertEqual(
                len([c for c in api.call_args_list if c.args[0] == "sendDocument"]), 1
            )

    def test_launch(self):
        with (
            patch.dict(
                os.environ, PDFSCAN_JOB="projects/p/locations/us-central1/jobs/worker"
            ),
            patch("google.auth.default", return_value=(None, None)),
            patch("google.auth.transport.requests.AuthorizedSession") as s,
        ):
            cloud.launch("a" * 32)
            call = s.return_value.__enter__.return_value.post.call_args
            self.assertTrue(call.args[0].endswith("/jobs/worker:run"))
            self.assertEqual(
                call.kwargs["json"]["overrides"]["containerOverrides"][0]["env"][0][
                    "name"
                ],
                "PDFSCAN_ID",
            )

    def test_technical_failure_is_visible_to_cloud(self):
        job = "e" * 32
        self.g.submit(job, dict(opts=bot.DEFAULT, document={"file_name":"input.pdf"}))
        with patch.object(bot, "api", return_value={"message_id":1}), \
             patch.object(bot, "fetch", side_effect=RuntimeError("test")):
            with self.assertRaisesRegex(RuntimeError, "delivery failed"):
                cloud.worker(self.store, job)
        self.assertEqual(self.g.status(job)["end"], "error")

    def test_launch_timeout_does_not_duplicate_delivery(self):
        job = "a" * 32
        def uncertain(key):
            self.jobs.append(key)
            if len(self.jobs) == 1:
                raise TimeoutError()
        self.g.start = uncertain
        self.g.submit(job, dict(opts=bot.DEFAULT, document={"file_name":"input.pdf"}))
        self.assertEqual(self.jobs, [job, job])
        with patch.object(bot, "api", return_value={"message_id":1}) as api, \
             patch.object(bot, "fetch", return_value=document()):
            for key in self.jobs:
                cloud.worker(self.store, key)
            self.assertEqual(sum(c.args[0]=="sendDocument" for c in api.call_args_list), 1)
