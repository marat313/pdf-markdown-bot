# Security and privacy

Do not publish Telegram tokens, API hashes, personal owner IDs, private documents, upload links, or logs containing credentials. Store configuration in environment variables or a restricted local .env file.

Report suspected vulnerabilities privately through GitHub's private vulnerability reporting feature if enabled. If it is unavailable, contact the maintainer privately; do not post exploit details or personal data in a public issue.

If a token is exposed, revoke it through BotFather and replace it in every deployment. Removing a secret from the current tree does not remove it from Git history.

Run only trusted instances, restrict owner access, use HTTPS for browser uploads, and keep dependencies updated. Telegram and hosting providers may retain documents; consult their policies. This project has not undergone an independent security audit.
