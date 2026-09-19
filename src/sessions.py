"""Session registry: monitored origins, RouteViews sessions, incident periods.

A session is five hours of 15-minute update files from one collector.
Each incident period pairs one incident session with ordinary-day
sessions at the same hours from adjacent weeks.
"""

# Monitored origin ASes: Meta, Rogers, Cloudflare, Google, Lumen/Level3,
# Microsoft, Optus.
ORIGINS = ["32934", "812", "13335", "15169", "3356", "8075", "4804"]

# name -> (date YYYYMMDD, start hour UTC, hours)
SESSIONS = {
    # incident sessions
    "fb_outage":   ("20211004", 12, 5),
    "leak2019":    ("20190624", 8, 5),
    "rogers":      ("20220708", 5, 5),
    "mainone2018": ("20181112", 18, 5),
    "level3_2020": ("20200830", 7, 5),
    "azure2023":   ("20230125", 4, 5),
    "optus2023":   ("20231107", 14, 5),
    # ordinary days at matched hours from adjacent weeks
    "q2021a": ("20210920", 12, 5), "q2021b": ("20210928", 12, 5),
    "q2021c": ("20210929", 12, 5), "q2021d": ("20210930", 12, 5),
    "q2019a": ("20190617", 8, 5), "q2019b": ("20190618", 8, 5),
    "q2019c": ("20190619", 8, 5),
    "q2022a": ("20220701", 5, 5), "q2022b": ("20220705", 5, 5),
    "q2022c": ("20220706", 5, 5),
    "q2018a": ("20181105", 18, 5), "q2018b": ("20181119", 18, 5),
    "q2018c": ("20181126", 18, 5),
    "q2020a": ("20200826", 7, 5), "q2020b": ("20200902", 7, 5),
    "q2020c": ("20200909", 7, 5),
    "q2023a": ("20230111", 4, 5), "q2023b": ("20230118", 4, 5),
    "q2023c": ("20230201", 4, 5),
    "q2023d": ("20231031", 14, 5), "q2023e": ("20231102", 14, 5),
    "q2023f": ("20231114", 14, 5),
}

# Incident periods: incident session, victim origin, onset (UTC, from the
# public timeline), and the ordinary-day sessions of that period.
PERIODS = {
    "fb2021":      {"incident": "fb_outage",   "origin": "32934", "onset": "15:39",
                    "label": "Facebook outage",
                    "ordinary": ["q2021a", "q2021b", "q2021c", "q2021d"]},
    "leak2019":    {"incident": "leak2019",    "origin": "13335", "onset": "10:34",
                    "label": "Cloudflare route leak",
                    "ordinary": ["q2019a", "q2019b", "q2019c"]},
    "rogers2022":  {"incident": "rogers",      "origin": "812",   "onset": "08:44",
                    "label": "Rogers outage",
                    "ordinary": ["q2022a", "q2022b", "q2022c"]},
    "mainone2018": {"incident": "mainone2018", "origin": "15169", "onset": "21:12",
                    "label": "Google route leak",
                    "ordinary": ["q2018a", "q2018b", "q2018c"]},
    "level3_2020": {"incident": "level3_2020", "origin": "3356",  "onset": "10:04",
                    "label": "Level 3 outage",
                    "ordinary": ["q2020a", "q2020b", "q2020c"]},
    "azure2023":   {"incident": "azure2023",   "origin": "8075",  "onset": "07:08",
                    "label": "Azure outage",
                    "ordinary": ["q2023a", "q2023b", "q2023c"]},
    "optus2023":   {"incident": "optus2023",   "origin": "4804",  "onset": "17:05",
                    "label": "Optus outage",
                    "ordinary": ["q2023d", "q2023e", "q2023f"]},
}

# Sessions also collected from the second collector: every incident session
# and the first ordinary day of each period.
LINX_SESSIONS = ["fb_outage", "leak2019", "rogers", "mainone2018", "level3_2020",
                 "azure2023", "optus2023",
                 "q2021a", "q2019a", "q2022a", "q2018a", "q2020a", "q2023a", "q2023d"]


def ordinary_sessions():
    return [s for p in PERIODS.values() for s in p["ordinary"]]


def incident_sessions():
    return [p["incident"] for p in PERIODS.values()]
