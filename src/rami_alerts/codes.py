"""Code tables published by the source (GeneralTablesApi), mirrored for display."""

KINDS = {
    1: "מכרז פומבי",
    2: "הרשמה והגרלה",
    3: "מגרש בלתי מסוים",
    4: "קדימות לפי עדיפות",
    5: "מחיר מטרה",
    6: "דיור להשכרה",
    7: "מחיר למשתכן",
    8: "דיור במחיר מופחת",
    9: "מכרז ייזום",
    10: "מכרז עמידר",
    11: "החברה לפיתוח עכו",
}

# Table -1. (Table 318 has the same name but numbers the values differently.)
PURPOSES = {
    1: "צמודת קרקע",
    2: "בנייה רוויה",
    3: "מסחר ומשרדים",
    4: "תעשייה",
    5: "מוסדות ומבני ציבור",
    7: "תחנת דלק",
    8: "מלונאות",
    9: "ספורט, נופש ותיירות",
    10: "כרייה וחציבה",
    11: "חקלאות",
    12: "מגורים, מסחר ונופש",
    13: "דיור מוגן",
    18: "הטמנת פסולת",
    20: "דיור להשכרה",
    23: "אנרגיה מתחדשת",
    25: "כרייה וחציבה",
    26: "תעסוקה",
    27: "תעסוקת נשים",
    99: "אחר",
}

# What the user picks: group id -> (label, source codes). Unlisted codes count as "other".
PURPOSE_GROUPS = {
    1: ("צמודת קרקע", frozenset({1})),
    2: ("בנייה רוויה", frozenset({2})),
    3: ("מגורים ומסחר", frozenset({12})),
    4: ("השכרה ודיור מוגן", frozenset({13, 20})),
    5: ("מסחר, תעשייה ותיירות", frozenset({3, 4, 8, 9, 26, 27})),
    9: ("אחר", frozenset()),
}
OTHER_GROUP = 9


def purpose_group(code: int) -> int:
    return next((g for g, (_, members) in PURPOSE_GROUPS.items() if code in members), OTHER_GROUP)


REGIONS = {
    1: "ירושלים",
    2: "צפון",
    3: "חיפה",
    4: "מרכז",
    5: "תל אביב",
    6: "דרום",
    7: 'יו"ש',
}

# Population codes (table -2)
DISABILITY, HOMELESS, MINORITY_SECURITY, GENERAL_PUBLIC = 1, 3, 4, 5
RESERVE_ANY = frozenset({6})
RESERVE_COMBAT = frozenset({7})
RESERVE_COMBAT_LOCAL = frozenset({8, 10, 11})
RESERVE_ACTIVE_LOCAL = frozenset({9, 12, 13})
LOCALS = frozenset({14, 15, 16})
COUNCIL_LEVEL = frozenset({10, 12, 15})
POPULATION_CODES = (1, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16)
