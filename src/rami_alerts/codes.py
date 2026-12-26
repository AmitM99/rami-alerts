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

PURPOSES = {
    1: "בנייה רוויה",
    2: "צמודת קרקע",
    3: "דיור מוגן",
    4: "תעסוקה",
    5: "כרייה וחציבה",
    6: "אנרגיה מתחדשת",
    7: "תחנת כוח",
    99: "אחר",
}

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
