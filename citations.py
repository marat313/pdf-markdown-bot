"""Non-destructive citation labels, independent of book layout or font."""

from collections import defaultdict
from functools import lru_cache
import re
import unicodedata as ud

# Alternative spellings in canonical surah order. Never used to rewrite a quote.
UZ = """Fotiha Baqara Oli-Imron Niso Moida An'om A'rof Anfol Tavba Yunus
Hud Yusuf Ra'd Ibrohim Hijr Nahl Isro Kahf Maryam Toho
Anbiyo Haj Mo'minun Nur Furqon Shuaro Naml Qasas Ankabut Rum
Luqmon Sajda Ahzob Saba Fotir Yosin Soffot Sod Zumar G'ofir
Fussilat Sho'ro Zuxruf Duxon Josiya Ahqof Muhammad Fath Hujurot Qof
Zoriyot Tur Najm Qamar Rahmon Voqea Hadid Mujodala Hashr Mumtahana
Sof Juma Munofiqun Tag'obun Taloq Tahrim Mulk Qalam Hoqqa Maorij
Nuh Jin Muzzammil Muddassir Qiyomat Inson Mursalot Naba Naziot Abasa
Takvir Infitor Mutaffifin Inshiqoq Buruj Toriq A'lo G'oshiya Fajr Balad
Shams Layl Zuho Sharh Tiyn Alaq Qadr Bayyina Zalzala Odiyot
Qoria Takosur Asr Humaza Fil Quraysh Mo'un Kavsar Kofirun Nasr
Masad Ixlos Falaq Nos"""
CY = """Фотиҳа Бақара Оли-Имрон Нисо Моида Анъом Аъроф Анфол Тавба Юнус
Ҳуд Юсуф Раъд Иброҳим Ҳижр Наҳл Исро Каҳф Марям Тоҳо
Анбиё Ҳаж Мўминун Нур Фурқон Шуаро Намл Қасас Анкабут Рум
Луқмон Сажда Аҳзоб Сабаъ Фотир Ёсин Соффот Сод Зумар Ғофир
Фуссилат Шўро Зухруф Духон Жосия Аҳқоф Муҳаммад Фатҳ Ҳужурот Қоф
Зориёт Тур Нажм Қамар Раҳмон Воқеа Ҳадид Мужодала Ҳашр Мумтаҳана
Соф Жума Мунофиқун Тағобун Талоқ Таҳрим Мулк Қалам Ҳоққа Маориж
Нуҳ Жин Муззаммил Муддассир Қиёмат Инсон Мурсалот Наба Нозиот Абаса
Таквир Инфитор Мутаффифин Иншиқоқ Буруж Ториқ Аъло Ғошия Фажр Балад
Шамс Лайл Зуҳо Шарҳ Тийн Алақ Қадр Баййина Залзала Одиёт
Қориа Такосур Аср Ҳумаза Фил Қурайш Моъун Кавсар Кофирун Наср
Масад Ихлос Фалақ Нос"""
RU = """Фатиха Бакара Аль-Имран Ниса Маида Анам Араф Анфаль Тауба Юнус
Худ Юсуф Рад Ибрахим Хиджр Нахль Исра Кахф Марьям Та-Ха
Анбия Хадж Муминун Нур Фуркан Шуара Намль Касас Анкабут Рум
Лукман Саджда Ахзаб Саба Фатыр Ясин Саффат Сад Зумар Гафир
Фуссилят Шура Зухруф Духан Джасия Ахкаф Мухаммад Фатх Худжурат Каф
Зарият Тур Наджм Камар Рахман Вакиа Хадид Муджадиля Хашр Мумтахана
Сафф Джумуа Мунафикун Тагабун Талак Тахрим Мульк Калям Хакка Мааридж
Нух Джинн Муззаммиль Муддассир Кияма Инсан Мурсалят Наба Назиат Абаса
Таквир Инфитар Мутаффифин Иншикак Бурудж Тарик Аля Гашия Фаджр Баляд
Шамс Лейль Духа Шарх Тин Аляк Кадр Баййина Зальзаля Адият
Кариа Такасур Аср Хумаза Филь Курайш Маун Каусар Кафирун Наср
Масад Ихляс Фаляк Нас"""
TR = """Fâtiha Bakara Âl-i-İmrân Nisâ Mâide Enâm Araf Enfâl Tevbe Yûnus
Hûd Yûsuf Rad İbrâhîm Hicr Nahl İsrâ Kehf Meryem Tâhâ
Enbiyâ Hac Mü'minûn Nûr Furkân Şuarâ Neml Kasas Ankebût Rûm
Lokmân Secde Ahzâb Sebe Fâtır Yâsîn Sâffât Sâd Zümer Mü'min
Fussilet Şûrâ Zuhruf Duhân Câsiye Ahkâf Muhammed Fetih Hucurât Kâf
Zâriyât Tûr Necm Kamer Rahmân Vâkıa Hadîd Mücâdele Haşr Mümtehine
Saf Cuma Münâfikûn Tegâbün Talâk Tahrîm Mülk Kalem Hâkka Meâric
Nûh Cin Müzzemmil Müddessir Kıyâmet İnsân Mürselât Nebe Nâziât Abese
Tekvîr İnfitâr Mutaffifîn İnşikâk Bürûc Târık Alâ Gâşiye Fecr Beled
Şems Leyl Duhâ İnşirâh Tîn Alak Kadr Beyyine Zilzâl Âdiyât
Kâria Tekâsür Asr Hümeze Fîl Kureyş Mâûn Kevser Kâfirûn Nasr
Tebbet İhlâs Felak Nâs"""
# Tanzil metadata, https://tanzil.net/res/text/metadata/quran-data.xml
AR = "الفاتحة البقرة آل-عمران النساء المائدة الأنعام الأعراف الأنفال التوبة يونس هود يوسف الرعد ابراهيم الحجر النحل الإسراء الكهف مريم طه الأنبياء الحج المؤمنون النور الفرقان الشعراء النمل القصص العنكبوت الروم لقمان السجدة الأحزاب سبإ فاطر يس الصافات ص الزمر غافر فصلت الشورى الزخرف الدخان الجاثية الأحقاف محمد الفتح الحجرات ق الذاريات الطور النجم القمر الرحمن الواقعة الحديد المجادلة الحشر الممتحنة الصف الجمعة المنافقون التغابن الطلاق التحريم الملك القلم الحاقة المعارج نوح الجن المزمل المدثر القيامة الانسان المرسلات النبإ النازعات عبس التكوير الإنفطار المطففين الإنشقاق البروج الطارق الأعلى الغاشية الفجر البلد الشمس الليل الضحى الشرح التين العلق القدر البينة الزلزلة العاديات القارعة التكاثر العصر الهمزة الفيل قريش الماعون الكوثر الكافرون النصر المسد الإخلاص الفلق الناس"
EN = "Al-Faatiha Al-Baqara Aal-i-Imraan An-Nisaa Al-Maaida Al-An'aam Al-A'raaf Al-Anfaal At-Tawba Yunus Hud Yusuf Ar-Ra'd Ibrahim Al-Hijr An-Nahl Al-Israa Al-Kahf Maryam Taa-Haa Al-Anbiyaa Al-Hajj Al-Muminoon An-Noor Al-Furqaan Ash-Shu'araa An-Naml Al-Qasas Al-Ankaboot Ar-Room Luqman As-Sajda Al-Ahzaab Saba Faatir Yaseen As-Saaffaat Saad Az-Zumar Al-Ghaafir Fussilat Ash-Shura Az-Zukhruf Ad-Dukhaan Al-Jaathiya Al-Ahqaf Muhammad Al-Fath Al-Hujuraat Qaaf Adh-Dhaariyat At-Tur An-Najm Al-Qamar Ar-Rahmaan Al-Waaqia Al-Hadid Al-Mujaadila Al-Hashr Al-Mumtahana As-Saff Al-Jumu'a Al-Munaafiqoon At-Taghaabun At-Talaaq At-Tahrim Al-Mulk Al-Qalam Al-Haaqqa Al-Ma'aarij Nooh Al-Jinn Al-Muzzammil Al-Muddaththir Al-Qiyaama Al-Insaan Al-Mursalaat An-Naba An-Naazi'aat Abasa At-Takwir Al-Infitaar Al-Mutaffifin Al-Inshiqaaq Al-Burooj At-Taariq Al-A'laa Al-Ghaashiya Al-Fajr Al-Balad Ash-Shams Al-Lail Ad-Dhuhaa Ash-Sharh At-Tin Al-Alaq Al-Qadr Al-Bayyina Az-Zalzala Al-Aadiyaat Al-Qaari'a At-Takaathur Al-Asr Al-Humaza Al-Fil Quraish Al-Maa'un Al-Kawthar Al-Kaafiroon An-Nasr Al-Masad Al-Ikhlaas Al-Falaq An-Naas"
EXTRA = {
    1: "Fatihah Фатиха",
    2: "بقره Baqarah Бакара Бақара",
    3: "Imran Имрон Имран",
    4: "Nisaa النساء",
    5: "Maidah",
    9: "Tawbah",
    18: "Кехф Кахф Кәһф Кахаф",
    20: "Toha Taha To-ha Тоҳа Таха Таһа",
    28: "Qasos Qasas Qasaslar Касас Қасос",
    83: "Mutoffifin Mutaffifin Mutatfifin Мутоффифин",
    19: "Мәриям",
    23: "Muminun",
    24: "Noor",
    36: "Ясин Йасин Yasin",
    40: "Ghafir",
    55: "Rahman",
    67: "Мүлк",
    112: "Ikhlas Ихлас Ыклас Ыхлас",
    113: "Фалак Фәләқ",
    114: "Наас",
}


def key(s):
    s = (
        ud.normalize("NFKC", s)
        .casefold()
        .replace("ی", "ي")
        .replace("ک", "ك")
        .replace("ى", "ي")
        .replace("ٱ", "ا")
        .replace("ı", "i")
    )
    s = re.sub(
        r"^(?:аль?|ар|ас|аш|ат|ан|аз|ад|al|ar|as|ash|at|an|az|ad|el)[ ‑–-]+", "", s
    )
    return "".join(c for c in ud.normalize("NFD", s) if c.isalpha() and c != "ـ")


@lru_cache(maxsize=2)
def lookup(entries):
    index = defaultdict(set)
    for row in (UZ, CY, RU, TR, AR, EN):
        assert len(row.split()) == 114
        for n, name in enumerate(row.split(), 1):
            index[key(name)].add(n)
    for n, variants in EXTRA.items():
        for name in variants.split():
            index[key(name)].add(n)
    for name, n in entries:
        index[key(name)].add(n)
    return {k: next(iter(ids)) for k, ids in index.items() if k and len(ids) == 1}


# Preserve all original punctuation, including enclosing brackets.
S = r"[ \t\u00a0]*(?:\n[ \t]*)?"
NAME = r"(?:(?:аль?|ар|ас|аш|ат|ан|аз|ад|al|ar|as|ash|at|an|az|ad|el)[ ‑–-])?[^\W\d_][\w\u064b-\u065f’‘ʻʼ'‑–-]{0,32}"
LABEL = r"(?:сураси(?:нинг)?|surasi(?:ning)?|сүрө(?:сү|сүнүн)?|сүре(?:сі|сінің)?|s[uü]resi|сура)"
AY = r"(?:аят(?:ы|тар|ов|а)?|оят(?:лар(?:дан|ида)?|дан|ида|и)?|oyat(?:lar(?:dan|ida)?|dan|ida|i)?|ayahs?|verses?|âyet|ayet|الآي(?:ة|ات)|آية|آیه)"
PREFIX = r"(?:сура|сүрө|сүре|surah?|sûre|سورة|سوره)"
NUM = r"(?P<start>\d{1,3})(?:(?:[ \t]*[-‑–—−][ \t]*|[ \t]*[-‑–]?(?:ояти?дан|oyati?dan)\s+)(?P<end>\d{1,3}))?(?!\d)"
NAMED = re.compile(
    rf"(?<!\w)(?P<open>[(\[（]{S})?(?P<prefix>{PREFIX}\s+)?[«“\"]?(?P<name>Оли[ \t\n-]+имрон|Oli[ \t-]+imron|{NAME})[»”\"]?"
    rf"(?P<label>\s+{LABEL})?{S}(?P<sep>[,،:/：.]|(?<=\s)){S}(?P<verse>{AY}\s+)?{NUM}"
    rf"(?P<suffix>[ \t]*(?:[-–]|\.(?=\s*(?:ayet|âyet)))?[ \t]*{AY}\w*)?(?![\w–—-])(?P<close>\.?[ \t]*[)\]）])?",
    re.I,
)
NUMBERED = re.compile(
    rf"(?<!\w)(?:[(\[])?{PREFIX}\s+(?P<n>\d{{1,3}}){S}[,،:]?{S}{AY}\s+{NUM}(?!\w)[)\]]?",
    re.I,
)


def label(text, names, limits):
    index = lookup(tuple(names.items()))

    def add(m):
        d = m.groupdict()
        n = int(d["n"]) if "n" in d else index.get(key(d["name"]))
        if not n or n >= len(limits):
            return m[0]
        if "n" not in d and not (
            d["prefix"]
            or d["label"]
            or d["verse"]
            or d["suffix"]
            or d["open"]
            and d["close"]
            or d["sep"] in (":", "：", "/")
        ):
            return m[0]
        # A heading such as "Шарҳ:" followed by a numbered list is not a citation.
        if not (
            d.get("prefix")
            or d.get("label")
            or d.get("open")
            or d.get("verse")
            or d.get("suffix")
        ):
            if "\n" in m[0] or (
                n == 94
                and key(d["name"]) == key("Шарҳ")
                and re.match(r"[.)]", text[m.end() : m.end() + 1])
            ):
                return m[0]
        first, last = int(d["start"]), int(d["end"] or d["start"])
        if not 1 <= first <= last <= limits[n]:
            return m[0]
        if re.match(r"[ \t]*(?:\[\d+:|[-–—,،:/]\s*\d)", text[m.end() : m.end() + 24]):
            return m[0]
        span = f"{first}–{last}" if d["end"] else str(first)
        return m[0] + f" [{n}:{span}]"

    text = NUMBERED.sub(add, text)
    return NAMED.sub(add, text)


# A standalone verse number is not a chapter identifier. Resolve it only
# when the preceding text ends in a unique, matching Quran quotation.
MARK = re.compile(
    r"(?:۝[ \t]*\d{1,3}(?!\d)|[﴿﴾][ \t]*\d{1,3}[ \t]*[﴿﴾]|[\[(]\d{1,3}[\])])"
)


def skeleton(t):
    t = (
        ud.normalize("NFKC", t)
        .replace("ٱ", "ا")
        .replace("ى", "ي")
        .replace("ی", "ي")
        .replace("ک", "ك")
    )
    return re.sub("[^ء-غف-ي]", "", t)


@lru_cache(maxsize=1)
def verse_index():
    import checkrefs

    verses, _ = checkrefs.database()
    groups = defaultdict(list)
    for (n, i), verse in verses.items():
        value = skeleton(verse)
        if i == 1 and n not in (1, 9):
            value = value.removeprefix(skeleton(verses[1, 1]))
        groups[i].append((n, value))
    return groups


def marked(text):
    def annotate(m):
        before = text[max(0, m.start() - 1200) : m.start()].rstrip()
        if not before or not re.search(
            r"[ء-ي\u064b-\u065f\u0670\u06d6-\u06ed]$", before
        ):
            return m[0]
        if re.match(r"\s*\[\d+:", text[m.end() : m.end() + 24]):
            return m[0]
        num = int(re.search(r"\d+", m[0])[0])
        tail = skeleton(
            re.split(
                r"[^\u0621-\u065f\u0670\u0671\u06d6-\u06dc\u06df-\u06ed\s]", before
            )[-1]
        )
        if len(tail) < 8:
            return m[0]
        candidates = [
            n
            for n, s in verse_index().get(num, ())
            if s == tail or (len(tail) >= 20 and s.endswith(tail))
        ]
        if len(candidates) != 1:
            return m[0]
        return m[0] + f" [{candidates[0]}:{num}]"

    return MARK.sub(annotate, text)


# A verse heading has a number before the quotation rather than after it.
# Resolve only when the nearby Arabic matches a unique verse with that number.
HEADING = re.compile(
    r"(?im)^[ \t]*(?:#{1,6}\s*)?(?:\*\*)?(?:(?P<n1>\d{1,3})[ \t]*[-‑– ]?[ \t]*(?:оят|oyat|аят|ayet|verse|آية)|(?:аят|verse|آية)[ \t]+(?P<n2>\d{1,3}))(?:\*\*)?[ \t]*$"
)


def heading_labels(text, verses):
    from quran_verify import matched_excerpt, key as arabic_key
    groups = defaultdict(list)
    for (n, i), value in verses.items():
        groups[i].append((n, value))
    inserts = []
    for m in HEADING.finditer(text):
        number = int(m["n1"] or m["n2"])
        after = text[m.end():m.end()+1400]
        # Never search beyond the next heading or source page boundary.
        stop = re.search(r"(?m)^\s*(?:<!-- PdfScan source page:|#{1,6}\s)|\n\s*\d{1,3}[-‑– ](?:oyat|оят|аят)\b", after)
        if stop:
            after = after[:stop.start()]
        quote = []
        end = 0
        for line in re.finditer(r"[^\n]+", after):
            value = line[0].strip()
            letters = arabic_key(value)
            if len(letters) >= 3 and not re.search(r"[A-Za-zА-Яа-я]", value):
                quote.append(value)
                end = line.end()
            elif quote:
                break
        if not quote or len(arabic_key(" ".join(quote))) < 16:
            continue
        if re.search(r"\[\d+:\d+|Коран\s+\d+:\d+", after[:end+160]):
            continue
        hits = [n for n, value in groups.get(number, [])
                if matched_excerpt("\n".join(quote), value)[0]]
        if len(hits) == 1:
            inserts.append((m.end()+end, f" [{hits[0]}:{number}]"))
    for offset, label in reversed(inserts):
        text = text[:offset] + label + text[offset:]
    return text
