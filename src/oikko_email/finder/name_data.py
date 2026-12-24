"""Name tables for `names.py`. All entries are lowercase ASCII unless noted."""

HONORIFICS = frozenset(
    {
        "mr", "mrs", "ms", "miss", "mx", "dr", "prof", "sir", "dame", "rev", "fr", "eng", "engr",
        "ing", "adv", "capt", "col", "gen", "lt", "sgt", "hon", "sra", "dra", "herr", "frau",
        "mme", "mlle", "dipl", "alhaj", "hajji",
    }
)  # fmt: skip
# Only at the end of a name: "Jane Doe, MD" is a doctor, "Md. Rahim" is a Muhammad.
SUFFIXES = frozenset(
    {
        "jr", "sr", "ii", "iii", "iv", "v", "phd", "md", "mba", "cpa", "esq", "pe", "rn", "dds",
        "jd", "msc", "bsc", "ma", "ba", "pmp", "cfa", "shrm", "cissp", "mph", "dvm", "do",
        # Trade and professional credentials people put after their names on LinkedIn.
        "csp", "cpmr", "asla", "leed", "ap", "capp", "cpp", "atd", "cmco", "asm", "cda", "cfp",
        "cma", "cia", "sphr", "phr", "cpsm", "cfm", "fma", "rpa", "chst", "ohst", "cih", "cem",
        "cpe", "ccm", "pmi", "aia", "ncarb", "cgc", "cbo", "cpcu", "clu", "chfc", "ea", "cgma",
    }
)  # fmt: skip
PARTICLES = frozenset(
    {
        "van", "von", "de", "del", "della", "der", "den", "da", "di", "do", "dos", "das", "du",
        "la", "le", "las", "los", "st", "ter", "ten", "zu", "zur", "al", "el", "bin", "binti",
        "bint", "ibn", "abu", "ben", "y", "e",
    }
)  # fmt: skip

# NAME-8: an abbreviation is never used as a first name; the full spelling can be one.
MUHAMMAD_SHORT = frozenset({"md", "mohd", "mhd", "muhd", "mohmd"})
MUHAMMAD = (
    "mohammed", "muhammad", "mohamed", "mohammad", "mohamad", "muhammed", "mohamud",
)  # fmt: skip

# NAME-9: spellings of the same name.
SPELLINGS = (
    MUHAMMAD,
    ("ahmed", "ahmad", "ahmet"),
    ("yousef", "yusuf", "youssef", "yousuf", "yosef"),
    ("hussein", "hussain", "husain", "hossain", "hossein"),
    ("hassan", "hasan"),
    ("omar", "umar", "omer"),
    ("osman", "uthman", "othman"),
    ("khaled", "khalid"),
    ("saeed", "said", "saied"),
    ("sayed", "syed", "sayyid"),
    ("ibrahim", "ebrahim"),
    ("ismail", "ismael"),
    ("mustafa", "mostafa", "moustafa"),
    ("mahmoud", "mahmud", "mahmood"),
    ("fatima", "fatema", "fatma"),
    ("aisha", "ayesha", "aysha"),
    ("khadija", "khadiza"),
    ("rahman", "rehman"),
    ("chowdhury", "choudhury", "chaudhary", "chaudhry", "chowdhry"),
    ("uddin", "udddin", "ud-din"),
    ("sheikh", "shaikh", "shaik"),
    ("begum", "begam"),
    ("sergey", "sergei"), ("dmitry", "dmitri", "dmitriy"), ("alexey", "aleksey", "alexei"),
    ("alexander", "aleksandr", "alexandr"), ("yury", "yuri", "iurii"),
    ("kathryn", "katherine", "catherine", "kathrin"), ("steven", "stephen"),
    ("jeffrey", "geoffrey"), ("eric", "erik"), ("sara", "sarah"), ("jon", "john"),
)  # fmt: skip
ABDUL = frozenset({"abdul", "abdel", "abd", "abdur", "abdal"})

# NAME-11: formal name and its short forms; used in both directions.
NICKNAMES = {
    "alexander": ("alex",), "alexandra": ("alex", "sandra"), "andrew": ("andy", "drew"),
    "anthony": ("tony",), "barbara": ("barb",), "benjamin": ("ben",), "bradley": ("brad",),
    "catherine": ("cathy", "kate"), "charles": ("charlie", "chuck"), "christina": ("tina", "chris"),
    "christopher": ("chris",), "daniel": ("dan", "danny"), "david": ("dave",),
    "deborah": ("debbie", "deb"), "donald": ("don",), "douglas": ("doug",),
    "edward": ("ed", "ted", "eddie"), "elizabeth": ("liz", "beth", "lisa"), "frederick": ("fred",),
    "gregory": ("greg",), "jacob": ("jake",), "james": ("jim", "jimmy"),
    "jeffrey": ("jeff",), "jennifer": ("jen", "jenny"), "jessica": ("jess",), "jonathan": ("jon",),
    "joseph": ("joe",), "joshua": ("josh",), "katherine": ("kate", "kathy", "katie"),
    "kathleen": ("kathy",), "kenneth": ("ken",), "kimberly": ("kim",), "lawrence": ("larry",),
    "leonard": ("leo", "len"), "margaret": ("maggie", "meg", "peggy"), "matthew": ("matt",),
    "michael": ("mike",), "nathaniel": ("nate", "nathan"), "nicholas": ("nick",),
    "pamela": ("pam",), "patricia": ("pat", "trish"), "patrick": ("pat",), "peter": ("pete",),
    "philip": ("phil",), "raymond": ("ray",), "rebecca": ("becky",),
    "richard": ("rick", "rich", "dick"), "robert": ("bob", "rob", "bobby"), "ronald": ("ron",),
    "samantha": ("sam",), "samuel": ("sam",), "stephanie": ("steph",), "stephen": ("steve",),
    "steven": ("steve",), "susan": ("sue",), "theodore": ("ted", "theo"), "thomas": ("tom",),
    "timothy": ("tim",), "victoria": ("vicky",), "walter": ("walt",),
    "william": ("bill", "will", "billy"), "zachary": ("zach",),
}  # fmt: skip

# NAME-5: surnames that mark a Spanish or Portuguese double surname.
IBERIAN_SURNAMES = frozenset(
    """garcia lopez martinez rodriguez gonzalez hernandez perez sanchez ramirez torres flores
    rivera gomez diaz reyes morales cruz ortiz gutierrez chavez ramos ruiz alvarez mendoza vasquez
    vazquez castillo jimenez moreno romero herrera medina aguilar castro vargas fernandez munoz
    rojas navarro dominguez suarez delgado cabrera campos vega silva santos oliveira souza sousa
    pereira lima costa ferreira almeida ribeiro carvalho gomes martins araujo barbosa rocha dias
    nunes lopes rodrigues fernandes goncalves alves cardoso teixeira correia mendes""".split()
)
SPANISH = frozenset("ES MX AR CO CL PE VE EC GT CU BO DO HN PY SV NI CR PA UY PR".split())
PORTUGUESE = frozenset("BR PT AO MZ".split())
PORTUGUESE_SURNAMES = frozenset(
    """silva santos oliveira souza sousa pereira lima costa ferreira almeida ribeiro carvalho gomes
    martins araujo barbosa rocha dias nunes lopes rodrigues fernandes goncalves alves cardoso
    teixeira correia mendes""".split()
)

# NAME-7: common romanized surnames that are often written first.
EAST_ASIAN_SURNAMES = frozenset(
    """wang li zhang liu chen yang zhao huang zhou wu xu sun hu zhu gao lin he guo ma luo liang
    song zheng xie han tang feng yu dong xiao cheng cao yuan deng fu shen zeng peng lu su jiang cai
    jia ding wei xue ye yan pan du dai xia zhong tian ren fan fang shi yao tan liao zou xiong kong
    qin chan wong cheung lam leung ng chow tsang kim lee park choi jung jeong kang cho yoon jang lim
    shin seo kwon hwang ahn song yoo hong tanaka suzuki sato takahashi watanabe ito yamamoto
    nakamura kobayashi kato yoshida yamada sasaki yamaguchi matsumoto inoue kimura hayashi shimizu
    yamazaki mori abe ikeda hashimoto ishikawa ogawa""".split()
)
EAST_ASIA = frozenset("CN HK TW SG MO JP KR".split())
# Native script: two-character Chinese surnames, and Korean surnames as Koreans spell them.
COMPOUND_SURNAMES = frozenset({"欧阳", "歐陽", "司马", "司馬", "上官", "诸葛", "諸葛", "东方"})
KOREAN_SURNAMES = {
    "김": "kim", "이": "lee", "박": "park", "최": "choi", "정": "jung", "강": "kang", "조": "cho",
    "윤": "yoon", "장": "jang", "임": "lim", "한": "han", "오": "oh", "서": "seo", "신": "shin",
    "권": "kwon", "황": "hwang", "안": "ahn", "송": "song", "류": "ryu", "유": "yoo", "홍": "hong",
    "전": "jeon", "고": "ko", "문": "moon", "양": "yang", "손": "son", "배": "bae", "백": "baek",
    "허": "heo", "노": "noh", "남": "nam", "심": "shim", "하": "ha", "곽": "kwak", "성": "sung",
}  # fmt: skip
# Country names as they appear in lists, to ISO codes; only those that change name handling.
COUNTRIES = {
    "spain": "ES", "mexico": "MX", "argentina": "AR", "colombia": "CO", "chile": "CL", "peru": "PE",
    "venezuela": "VE", "ecuador": "EC", "brazil": "BR", "brasil": "BR", "portugal": "PT",
    "china": "CN", "hong kong": "HK", "taiwan": "TW", "singapore": "SG", "japan": "JP",
    "south korea": "KR", "korea": "KR", "republic of korea": "KR",
}  # fmt: skip
