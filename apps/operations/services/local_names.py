"""Suggest the local (Arabic) name of a laundry item from its English name, offline.

Known garment / household words are translated (longest phrase first); size, material and gender words are
placed after the noun, as Arabic puts adjectives after the noun ("Double Bed Sheet" -> "ملاءة سرير مزدوج").
Unknown words are written phonetically in Arabic letters. The result is a suggestion: staff can edit it.
"""
import re

PHRASES = {
    # garments
    "shirt": "قميص", "t shirt": "تي شيرت", "tshirt": "تي شيرت", "polo shirt": "قميص بولو", "polo": "بولو",
    "trouser": "بنطلون", "trousers": "بنطلون", "pant": "بنطلون", "pants": "بنطلون", "jeans": "جينز",
    "thobe": "ثوب", "thob": "ثوب", "thawb": "ثوب", "dishdasha": "دشداشة", "kandura": "كندورة",
    "ghutra": "غترة", "gutra": "غترة", "shemagh": "شماغ", "shmagh": "شماغ", "agal": "عقال", "egal": "عقال",
    "bisht": "بشت", "abaya": "عباية", "jalabiya": "جلابية", "jalabia": "جلابية", "shayla": "شيلة",
    "sheila": "شيلة", "hijab": "حجاب", "niqab": "نقاب", "dress": "فستان", "gown": "فستان سهرة",
    "skirt": "تنورة", "blouse": "بلوزة", "top": "بلوزة", "suit": "بدلة", "jacket": "جاكيت", "coat": "معطف",
    "over coat": "معطف", "overcoat": "معطف", "blazer": "بليزر", "waistcoat": "صديري", "sweater": "كنزة صوف",
    "pullover": "كنزة", "cardigan": "كارديجان", "hoodie": "هودي", "tie": "ربطة عنق", "scarf": "وشاح",
    "shawl": "شال", "vest": "فانيلة", "under shirt": "فانيلة", "undershirt": "فانيلة", "banian": "فانيلة",
    "underwear": "ملابس داخلية", "brief": "سروال داخلي", "socks": "جوارب", "sock": "جورب",
    "sirwal": "سروال", "serwal": "سروال", "wizar": "وزار", "izar": "إزار", "lungi": "وزار", "shorts": "شورت",
    "short pant": "شورت", "pyjama": "بيجامة", "pajama": "بيجامة", "night dress": "قميص نوم",
    "nightgown": "قميص نوم", "uniform": "زي موحد", "lab coat": "معطف مختبر", "apron": "مريلة",
    "overall": "أفرول", "coverall": "أفرول", "tracksuit": "بدلة رياضية", "track suit": "بدلة رياضية",
    "sportswear": "ملابس رياضية", "kurta": "كورتا", "saree": "ساري", "sari": "ساري", "salwar": "شلوار",
    "cap": "طاقية", "taqiyah": "طاقية", "kufi": "طاقية", "hat": "قبعة", "gloves": "قفازات", "belt": "حزام",
    "handkerchief": "منديل", "napkin": "منديل", "baby clothes": "ملابس أطفال", "school uniform": "زي مدرسي",
    "wedding dress": "فستان زفاف", "evening dress": "فستان سهرة", "jumpsuit": "جمبسوت", "kimono": "كيمونو",
    "cloth": "قماش", "clothes": "ملابس", "garment": "قطعة ملابس",
    # household
    "towel": "منشفة", "bath towel": "منشفة حمام", "hand towel": "منشفة يد", "face towel": "منشفة وجه",
    "bed sheet": "ملاءة سرير", "bedsheet": "ملاءة سرير", "sheet": "ملاءة", "bed spread": "مفرش سرير",
    "bedspread": "مفرش سرير", "bed cover": "مفرش سرير", "pillow": "وسادة", "pillow cover": "كيس وسادة",
    "pillow case": "كيس وسادة", "pillowcase": "كيس وسادة", "cushion": "مخدة", "cushion cover": "غطاء مخدة",
    "blanket": "بطانية", "duvet": "لحاف", "duvet cover": "غطاء لحاف", "quilt": "لحاف", "comforter": "لحاف",
    "mattress": "مرتبة", "mattress cover": "غطاء مرتبة", "curtain": "ستارة", "curtains": "ستائر",
    "carpet": "سجادة", "rug": "سجادة", "prayer mat": "سجادة صلاة", "prayer rug": "سجادة صلاة", "mat": "دعاسة",
    "door mat": "دعاسة", "table cloth": "مفرش طاولة", "tablecloth": "مفرش طاولة", "sofa cover": "غطاء كنب",
    "sofa": "كنب", "chair cover": "غطاء كرسي", "bathrobe": "روب حمام", "bath robe": "روب حمام", "robe": "روب",
    "shoes": "حذاء", "shoe": "حذاء", "sneakers": "حذاء رياضي", "bag": "حقيبة", "hand bag": "حقيبة يد",
    "handbag": "حقيبة يد", "teddy bear": "دمية دب", "toy": "لعبة", "car seat cover": "غطاء مقعد سيارة",
}
# words that follow the noun in Arabic
MODIFIERS = {
    "small": "صغير", "medium": "متوسط", "large": "كبير", "big": "كبير", "extra large": "كبير جدا",
    "xl": "كبير جدا", "single": "مفرد", "double": "مزدوج", "queen": "كوين", "king": "كينج", "twin": "توأم",
    "long": "طويل", "short": "قصير", "half": "نصف", "full": "كامل", "heavy": "ثقيل", "light": "خفيف",
    "thick": "سميك", "thin": "رقيق", "wool": "صوف", "woolen": "صوف", "woollen": "صوف", "silk": "حرير",
    "cotton": "قطن", "leather": "جلد", "linen": "كتان", "velvet": "مخمل", "denim": "جينز", "fur": "فرو",
    "suede": "شامواه", "synthetic": "صناعي", "embroidered": "مطرز", "white": "أبيض", "black": "أسود",
    "colored": "ملون", "coloured": "ملون", "men": "رجالي", "mens": "رجالي", "man": "رجالي", "gents": "رجالي",
    "gent": "رجالي", "ladies": "نسائي", "lady": "نسائي", "women": "نسائي", "womens": "نسائي",
    "woman": "نسائي", "kids": "أطفال", "kid": "أطفال", "child": "أطفال", "children": "أطفال", "baby": "أطفال",
    "boys": "أولاد", "girls": "بنات", "sleeve": "كم", "sleeves": "أكمام", "sleeveless": "بدون أكمام",
    "formal": "رسمي", "casual": "كاجوال", "summer": "صيفي", "winter": "شتوي", "new": "جديد",
    "set": "طقم", "pair": "زوج", "piece": "قطعة", "pcs": "قطع", "pc": "قطعة", "kg": "كيلو",
    "2 piece": "قطعتين", "3 piece": "ثلاث قطع", "two piece": "قطعتين", "three piece": "ثلاث قطع",
}
JOINERS = {"with": "مع", "and": "و", "&": "و", "without": "بدون", "for": "لـ", "of": ""}

# phonetic fallback for unknown words
DIGRAPHS = [("sh", "ش"), ("ch", "تش"), ("th", "ث"), ("kh", "خ"), ("gh", "غ"), ("ph", "ف"), ("ck", "ك"),
            ("ee", "ي"), ("oo", "و"), ("ou", "و"), ("ai", "اي"), ("ay", "اي"), ("ie", "ي"), ("ea", "ي")]
LETTERS = {"a": "ا", "b": "ب", "c": "ك", "d": "د", "e": "ي", "f": "ف", "g": "ج", "h": "ه", "i": "ي", "j": "ج",
           "k": "ك", "l": "ل", "m": "م", "n": "ن", "o": "و", "p": "ب", "q": "ق", "r": "ر", "s": "س", "t": "ت",
           "u": "و", "v": "ف", "w": "و", "x": "كس", "y": "ي", "z": "ز"}
VOWELS = set("aeiou")


def _phonetic(word):
    if word.isdigit():
        return word
    out, i = [], 0
    while i < len(word):
        two = word[i:i + 2]
        hit = next((ar for en, ar in DIGRAPHS if en == two), None)
        if hit:
            out.append(hit)
            i += 2
            continue
        ch = word[i]
        # short vowels inside a word are not written in Arabic; a leading vowel is written as alef
        if ch in VOWELS and 0 < i < len(word) - 1 and ch in "eiu" and word[i - 1] not in VOWELS:
            i += 1
            continue
        out.append("ا" if ch in VOWELS and i == 0 else LETTERS.get(ch, ""))
        i += 1
    return "".join(out)


def _words(name):
    name = name.lower().replace("t-shirt", "t shirt").replace("'", "")
    return [w for w in re.split(r"[^a-z0-9&]+", name) if w]


def local_name(name):
    """Arabic suggestion for an English item name ('' when the name is empty)."""
    words = _words(name or "")
    if not words:
        return ""
    whole = " ".join(words)
    if whole in PHRASES:
        return PHRASES[whole]
    nouns, mods, i = [], [], 0
    while i < len(words):
        for size in range(min(3, len(words) - i), 0, -1):
            phrase = " ".join(words[i:i + size])
            if phrase in PHRASES:
                nouns.append(PHRASES[phrase])
                break
            if phrase in MODIFIERS:
                mods.append(MODIFIERS[phrase])
                break
            if size == 1 and phrase in JOINERS:
                if JOINERS[phrase]:
                    nouns.append(JOINERS[phrase])
                break
            if size == 1:
                singular = phrase[:-1] if phrase.endswith("s") and phrase[:-1] in PHRASES else None
                nouns.append(PHRASES[singular] if singular else _phonetic(phrase))
        i += size
    return " ".join(nouns + mods).strip()
