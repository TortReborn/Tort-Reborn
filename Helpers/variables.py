import base64
import os
from dotenv import load_dotenv

load_dotenv()

# =============================================================================
# Profile resolution — who is this bot?
# =============================================================================
# A Discord bot token's first dot-segment is base64url of the application id,
# so the config profile is derived from the credential itself: the prod token
# cannot select test wiring and a dev token cannot resolve prod channels.
# BOT_PROFILE is honored only when no TOKEN is present (pytest, offline
# scripts); when both are set and disagree, that is a misconfiguration and we
# refuse to start rather than guess.

_PROFILE_BY_APP_ID = {
    "1364828461813862441": "prod",  # Tort
    "1400600774031183982": "test",  # dev bot
    "1453059860500578467": "test",  # dev bot 2
}


def _app_id_from_token(token: str) -> str | None:
    seg = token.split(".", 1)[0]
    try:
        decoded = base64.urlsafe_b64decode(seg + "=" * (-len(seg) % 4)).decode("ascii")
    except Exception:
        return None
    return decoded if decoded.isdigit() else None


def _resolve_profile() -> str:
    token = os.getenv("TOKEN", "").strip()
    override = os.getenv("BOT_PROFILE", "").strip().lower()
    if token:
        app_id = _app_id_from_token(token)
        profile = _PROFILE_BY_APP_ID.get(app_id)
        if profile is None:
            raise RuntimeError(
                f"TOKEN does not belong to a known bot application (app id {app_id!r}); "
                "refusing to guess a config profile. Add the application id to "
                "_PROFILE_BY_APP_ID in Helpers/variables.py if this is a new bot."
            )
        if override and override != profile:
            raise RuntimeError(
                f"BOT_PROFILE={override!r} disagrees with TOKEN's identity ({profile!r}); "
                "unset one of them."
            )
        return profile
    if override in ("prod", "test"):
        return override
    raise RuntimeError(
        "No TOKEN set and no BOT_PROFILE override; cannot select a config profile."
    )


PROFILE = _resolve_profile()
IS_TEST_PROFILE = PROFILE == "test"

ERROR_PING_USER_ID = os.getenv("ERROR_PING_USER_ID")
WYNNVENTORY_API_KEY = os.getenv("WYNNVENTORY_API_KEY", "")

# =============================================================================
# Environment-Specific Config
# =============================================================================

_ENV_CONFIG = {
    "test": {
        # Guild IDs
        "TAQ_GUILD_ID": 1369134564450107412,
        "EXEC_GUILD_ID": 1364751619018850405,
        # Channel IDs
        "WELCOME_CHANNEL_ID": 1369134566509514897,
        "ANNOUNCEMENT_CHANNEL_ID": 1411438316087148634,
        "FAQ_CHANNEL_ID": 1369134566295732334,
        "GUILD_BANK_CHANNEL_ID": 1369134567834783796,
        "BOT_LOG_CHANNEL_ID": 1473531947178528859,
        "ATTENTION_CHANNEL_ID": None,
        "ECO_LEARNING_CHANNEL_ID": None,
        "PROMOTION_CHANNEL_ID": 1565773497970728961,
        "TAQ_ROLES_CHANNEL_ID": 1369134566295732335,
        "BOT_COMMAND_CHANNEL_ID": 1369134566723293194,
        "RAID_COLLECTING_CHANNEL_ID": 1565772818086502620,
        "RAID_LOG_CHANNEL_ID": 1565772819206246421,
        "MEMBER_APP_CHANNEL_ID": 1367283441850122330,
        "HAMMERHEAD_APP_CHANNEL_ID": 1367283460292476991,
        "TASK_BOARD_CHANNEL_ID": 1565773485278503022,
        "MEETING_ANNOUNCEMENT_CHANNEL_ID": 1565773481537314847,
        "MILITARY_CHANNEL_ID": 1369134566979403789,
        "WAR_INFO_CHANNEL_ID": 1565772937183756331,
        "TERRITORY_TRACKER_CHANNEL_ID": 1369134566979403791,
        "GLOBAL_TERR_TRACKER_CHANNEL_ID": 1457380818845434068,
        "ERROR_CHANNEL_ID": 1473531947178528859,  # testing-logs (Dev)
        "GUILD_LOG_CHANNEL_ID": 1369134567834783798,
        "KICK_LIST_CHANNEL_ID": 1477598411728359505,
        "STORAGE_TRACKER_CHANNEL_ID": None,
        "SNIPE_LOG_CHANNEL_ID": 1485450296514707527,
        "ANNIHILATION_ANNOUNCEMENT_CHANNEL_ID": 1523404444195225851,
        "GENERAL_CHANNEL_ID": 1369134566295732327,
        "RULES_CHANNEL_ID": 1369134565964251245,
        # Role IDs
        "EXECUTIVE_ROLE_ID": 1565773345625219182,
        "SPEARHEAD_ROLE_ID": 1565810337645601003,
        "APP_MANAGER_ROLE_ID": 1565773348867285146,
        "EXEC_APP_MANAGER_ROLE_ID": 1565773348867285146,
        "MANUAL_REVIEW_ROLE_ID": 1565773357792755945,
        "MILITARY_ROLE_ID": 1369134565335236646,
        "HQ_TEAM_ROLE_ID": 1486367257641619537,
        "ANNIHILATION_PING_ROLE_ID": 1523404277043957921,
        "CARD_PING_ROLE_ID": 1548393718472511702,
        # Warning tracker (TAQ-79). None turns that half of Tasks/warning_forum_sync off.
        "WARNING_FORUM_CHANNEL_ID": 1565487313935405076,  # test exec: #warnings
        "DISHONORED_FISH_ROLE_ID": 1565772455996563629,   # Tort Test
        # Emoji strings (formatted Discord emoji, NOT raw IDs)
        "SHELL_EMOJI": "<:shells:1565773209352278147>",
        "ASPECT_EMOJI": "<:aspect_warrior:1565773211508019201>",
        "NOTG_EMOJI": "<:notg:1565773212996862112>",
        "TCC_EMOJI": "<:tcc:1565773216046125136>",
        "TNA_EMOJI": "<:tna:1565773217388433563>",
        "NOL_EMOJI": "<:nol:1565773214578118757>",
        "TWP_EMOJI": "<:wtp:1565773219158302751>",
        # Thread / Misc
        "SHELL_EXCHANGE_CHANNEL_ID": 1565772810490740918,
        "RATES_THREAD_ID": 1565774888248156220,
        "WAR_TICKET_CATEGORY_ID": 1528729472172429483,
        "SHELL_TICKET_CATEGORY_ID": 1528728098588196934,
        # Vanity roles
        "VANITY_ROLE_IDS": {
            "wars": {
                "t3": 1411440289159057561,  # Great White Shark (>=120 wars in 14d)
                "t2": 1411440397581811823,  # Orca             (>=80)
                "t1": 1411441013372751912,  # Mako Shark       (>=40)
            },
            "raids": {
                "t3": 1411440340556054630,  # Megalodon     (>=80 raids in 14d)
                "t2": 1411440801476771911,  # Mosasaurus    (>=50)
                "t1": 1411440932364222464,  # Liopleurodon  (>=30)
            },
        },
    },
    "prod": {
        # Guild IDs
        "TAQ_GUILD_ID": 729147655875199017,
        "EXEC_GUILD_ID": 784795827808763904,
        # Channel IDs
        "WELCOME_CHANNEL_ID": 748900470575071293,
        "ANNOUNCEMENT_CHANNEL_ID": 729162124223447040,
        "FAQ_CHANNEL_ID": 1386413126697877626,
        "GUILD_BANK_CHANNEL_ID": 1213515243041595442,
        "BOT_LOG_CHANNEL_ID": 1473526161131704331,
        "ATTENTION_CHANNEL_ID": None,
        "ECO_LEARNING_CHANNEL_ID": None,
        "PROMOTION_CHANNEL_ID": 1033401698695262379,
        "TAQ_ROLES_CHANNEL_ID": 1523984409538203789,
        "BOT_COMMAND_CHANNEL_ID": 744092522007101480,
        "RAID_COLLECTING_CHANNEL_ID": 1280196125340602478,
        "RAID_LOG_CHANNEL_ID": 1290713041285152788,
        "MEMBER_APP_CHANNEL_ID": 889162191150931978,
        "HAMMERHEAD_APP_CHANNEL_ID": 868490210294505493,
        "TASK_BOARD_CHANNEL_ID": 1211771155350822932,
        "MEETING_ANNOUNCEMENT_CHANNEL_ID": 868488553062092850,
        "MILITARY_CHANNEL_ID": 729162690760671244,
        "WAR_INFO_CHANNEL_ID": 1152966582834827344,
        "TERRITORY_TRACKER_CHANNEL_ID": 729162480000958564,
        "GLOBAL_TERR_TRACKER_CHANNEL_ID": 1454634575442743437,
        "ERROR_CHANNEL_ID": 1473526161131704331,  # logs
        "GUILD_LOG_CHANNEL_ID": 936679740385931414,
        "KICK_LIST_CHANNEL_ID": 1477349930556198954,
        "STORAGE_TRACKER_CHANNEL_ID": 1584573016518561813,
        "SNIPE_LOG_CHANNEL_ID": 1432204059548455062,
        "ANNIHILATION_ANNOUNCEMENT_CHANNEL_ID": 1422349335756017825,
        "GENERAL_CHANNEL_ID": 729162823900463115,
        "RULES_CHANNEL_ID": 729162016505331765,
        # Role IDs
        "EXECUTIVE_ROLE_ID": 1192976663185719467,
        "SPEARHEAD_ROLE_ID": 1565810028537974835,
        "APP_MANAGER_ROLE_ID": 870767928704921651,
        "EXEC_APP_MANAGER_ROLE_ID": 870767928704921651,
        "MANUAL_REVIEW_ROLE_ID": 1469587471326249063,
        "MILITARY_ROLE_ID": 894276062693949521,
        "HQ_TEAM_ROLE_ID": 1405514713554485309,
        "ANNIHILATION_PING_ROLE_ID": 1275082923812458506,
        "CARD_PING_ROLE_ID": 1548393155018104861,
        # Warning tracker (TAQ-79). None turns that half of Tasks/warning_forum_sync off.
        "WARNING_FORUM_CHANNEL_ID": 1565493644599890081,  # TE: #warnings
        "DISHONORED_FISH_ROLE_ID": 1355722335340068962,   # main Discord
        # Emoji strings (formatted Discord emoji, NOT raw IDs)
        "SHELL_EMOJI": "<:shells:1126608994526560306>",
        "ASPECT_EMOJI": "<:aspect_warrior:1371292000963395655>",
        "NOTG_EMOJI": "<:notg:1316539942524031017>",
        "TCC_EMOJI": "<:tcc:1316539938917060658>",
        "TNA_EMOJI": "<:tna:1316539936438222850>",
        "NOL_EMOJI": "<:nol:1316539940418621530>",
        "TWP_EMOJI": "<:wtp:1498097156282781847>",
        # Thread / Misc
        "SHELL_EXCHANGE_CHANNEL_ID": 1135510651981287424,
        "RATES_THREAD_ID": 1279379192626282579,
        "WAR_TICKET_CATEGORY_ID": 1304127131080589405,
        "SHELL_TICKET_CATEGORY_ID": 1135514777016344596,
        # Vanity roles
        "VANITY_ROLE_IDS": {
            "wars": {
                "t3": 1401236653472743668,  # Great White Shark (>=120 wars in 14d)
                "t2": 1401236428368642243,  # Orca             (>=80)
                "t1": 1401226770069590089,  # Mako Shark       (>=40)
            },
            "raids": {
                "t3": 1401281458164990022,  # Megalodon     (>=80 raids in 14d)
                "t2": 1401281504671305850,  # Mosasaurus    (>=50)
                "t1": 1401281543699431566,  # Liopleurodon  (>=30)
            },
        },
    },
}

_cfg = _ENV_CONFIG[PROFILE]

# =============================================================================
# Guild IDs
# =============================================================================

TAQ_GUILD_ID = _cfg["TAQ_GUILD_ID"]
EXEC_GUILD_ID = _cfg["EXEC_GUILD_ID"]
DEV_GUILD_ID = 1364751619018850405  # always the same — used for error logs

# ---- Server Buckets (DEV included only in test mode) ----
PERSONAL_TEST_GUILD_ID = 1352901131977625631  # personal test server
SECOND_TEST_GUILD_ID = 1495688335262486729    # second test server

_TEST_ONLY_GUILD_IDS = [DEV_GUILD_ID, PERSONAL_TEST_GUILD_ID, SECOND_TEST_GUILD_ID]

if IS_TEST_PROFILE:
    TAQ_GUILD_IDS = list(set([TAQ_GUILD_ID, *_TEST_ONLY_GUILD_IDS]))
    EXEC_GUILD_IDS = list(set([EXEC_GUILD_ID, *_TEST_ONLY_GUILD_IDS]))
    ALL_GUILD_IDS = list(set([TAQ_GUILD_ID, EXEC_GUILD_ID, *_TEST_ONLY_GUILD_IDS]))
else:
    TAQ_GUILD_IDS = [TAQ_GUILD_ID]
    EXEC_GUILD_IDS = [EXEC_GUILD_ID]
    ALL_GUILD_IDS = list(set([TAQ_GUILD_ID, EXEC_GUILD_ID]))

# ---- Home Guild IDs (canonical list of trusted guilds for admin commands) ----
HOME_GUILD_IDS = ALL_GUILD_IDS

# ---- Public Command Allowlist (everything NOT listed here is admin-only) ----
PUBLIC_COMMANDS = {
    'online', 'profile', 'priv-check', 'progress', 'raids',
    'worlds', 'map', 'treasury', 'lootpool',
    'snipe', 'graids',
}


def is_home_guild(guild_id: int) -> bool:
    """Check if a guild ID belongs to a home (trusted) guild."""
    return guild_id in HOME_GUILD_IDS

# =============================================================================
# Channel IDs
# =============================================================================

WELCOME_CHANNEL_ID = _cfg["WELCOME_CHANNEL_ID"]
ANNOUNCEMENT_CHANNEL_ID = _cfg["ANNOUNCEMENT_CHANNEL_ID"]
FAQ_CHANNEL_ID = _cfg["FAQ_CHANNEL_ID"]
GUILD_BANK_CHANNEL_ID = _cfg["GUILD_BANK_CHANNEL_ID"]
BOT_LOG_CHANNEL_ID = _cfg["BOT_LOG_CHANNEL_ID"]
ATTENTION_CHANNEL_ID = _cfg["ATTENTION_CHANNEL_ID"]
ECO_LEARNING_CHANNEL_ID = _cfg["ECO_LEARNING_CHANNEL_ID"]
PROMOTION_CHANNEL_ID = _cfg["PROMOTION_CHANNEL_ID"]
TAQ_ROLES_CHANNEL_ID = _cfg["TAQ_ROLES_CHANNEL_ID"]
BOT_COMMAND_CHANNEL_ID = _cfg["BOT_COMMAND_CHANNEL_ID"]
RAID_COLLECTING_CHANNEL_ID = _cfg["RAID_COLLECTING_CHANNEL_ID"]
RAID_LOG_CHANNEL_ID = _cfg["RAID_LOG_CHANNEL_ID"]
MEMBER_APP_CHANNEL_ID = _cfg["MEMBER_APP_CHANNEL_ID"]
HAMMERHEAD_APP_CHANNEL_ID = _cfg["HAMMERHEAD_APP_CHANNEL_ID"]
TASK_BOARD_CHANNEL_ID = _cfg["TASK_BOARD_CHANNEL_ID"]
MEETING_ANNOUNCEMENT_CHANNEL_ID = _cfg["MEETING_ANNOUNCEMENT_CHANNEL_ID"]
MILITARY_CHANNEL_ID = _cfg["MILITARY_CHANNEL_ID"]
WAR_INFO_CHANNEL_ID = _cfg["WAR_INFO_CHANNEL_ID"]
TERRITORY_TRACKER_CHANNEL_ID = _cfg["TERRITORY_TRACKER_CHANNEL_ID"]
GLOBAL_TERR_TRACKER_CHANNEL_ID = _cfg["GLOBAL_TERR_TRACKER_CHANNEL_ID"]
ERROR_CHANNEL_ID = _cfg["ERROR_CHANNEL_ID"]
GUILD_LOG_CHANNEL_ID = _cfg["GUILD_LOG_CHANNEL_ID"]
KICK_LIST_CHANNEL_ID = _cfg["KICK_LIST_CHANNEL_ID"]
STORAGE_TRACKER_CHANNEL_ID = _cfg["STORAGE_TRACKER_CHANNEL_ID"]
SNIPE_LOG_CHANNEL_ID = _cfg["SNIPE_LOG_CHANNEL_ID"]
ANNIHILATION_ANNOUNCEMENT_CHANNEL_ID = _cfg["ANNIHILATION_ANNOUNCEMENT_CHANNEL_ID"]
GENERAL_CHANNEL_ID = _cfg["GENERAL_CHANNEL_ID"]
RULES_CHANNEL_ID = _cfg["RULES_CHANNEL_ID"]
WARNING_FORUM_CHANNEL_ID = _cfg["WARNING_FORUM_CHANNEL_ID"]
SHELL_EXCHANGE_CHANNEL_ID = _cfg["SHELL_EXCHANGE_CHANNEL_ID"]
RATES_THREAD_ID = _cfg["RATES_THREAD_ID"]
WAR_TICKET_CATEGORY_ID = _cfg["WAR_TICKET_CATEGORY_ID"]
SHELL_TICKET_CATEGORY_ID = _cfg["SHELL_TICKET_CATEGORY_ID"]

# =============================================================================
# Role IDs
# =============================================================================

EXECUTIVE_ROLE_ID = _cfg["EXECUTIVE_ROLE_ID"]
SPEARHEAD_ROLE_ID = _cfg["SPEARHEAD_ROLE_ID"]
APP_MANAGER_ROLE_ID = _cfg["APP_MANAGER_ROLE_ID"]
APP_MANAGER_ROLE_MENTION = f"<@&{APP_MANAGER_ROLE_ID}>"
EXEC_APP_MANAGER_ROLE_ID = _cfg["EXEC_APP_MANAGER_ROLE_ID"]
EXEC_APP_MANAGER_ROLE_MENTION = f"<@&{EXEC_APP_MANAGER_ROLE_ID}>"
MANUAL_REVIEW_ROLE_ID = _cfg["MANUAL_REVIEW_ROLE_ID"]
MILITARY_ROLE_ID = _cfg["MILITARY_ROLE_ID"]
HQ_TEAM_ROLE_ID = _cfg["HQ_TEAM_ROLE_ID"]
ANNIHILATION_PING_ROLE_ID = _cfg["ANNIHILATION_PING_ROLE_ID"]
# The six-hour reel refresh mentions this role. 0 means no role exists yet:
# the refresh posts silently and /tank ping says so.
CARD_PING_ROLE_ID = _cfg["CARD_PING_ROLE_ID"]
DISHONORED_FISH_ROLE_ID = _cfg["DISHONORED_FISH_ROLE_ID"]
# Always prod — used for cross-server/DM checks that must validate against the real guild
PROD_TAQ_GUILD_ID      = _ENV_CONFIG["prod"]["TAQ_GUILD_ID"]
PROD_MILITARY_ROLE_ID  = _ENV_CONFIG["prod"]["MILITARY_ROLE_ID"]
RATES_PING_ROLE_ID = 1050233131183112255
VANITY_ROLE_IDS = _cfg["VANITY_ROLE_IDS"]

# =============================================================================
# Emoji Strings (formatted Discord emoji, NOT raw IDs)
# =============================================================================

SHELL_EMOJI = _cfg["SHELL_EMOJI"]
ASPECT_EMOJI = _cfg["ASPECT_EMOJI"]
NOTG_EMOJI = _cfg["NOTG_EMOJI"]
TCC_EMOJI = _cfg["TCC_EMOJI"]
TNA_EMOJI = _cfg["TNA_EMOJI"]
NOL_EMOJI = _cfg["NOL_EMOJI"]
TWP_EMOJI = _cfg["TWP_EMOJI"]

# =============================================================================
# Category / Channel Names (same across environments)
# =============================================================================

APP_CATEGORY_NAME = "Guild Applications"
INVITED_CATEGORY_NAME = "Invited"
CLOSED_CATEGORY_NAME = "Closed Applications"
APP_ARCHIVE_CHANNEL_NAME = "applications-archive"

# =============================================================================
# Misc Constants
# =============================================================================

WEBSITE_URL = "http://localhost:3000" if IS_TEST_PROFILE else "https://the-aquarium.com"
GUILD_CHAT_BRIDGE_TOKEN = os.getenv("GUILD_CHAT_BRIDGE_TOKEN", "")
GUILD_CHAT_BRIDGE_URL = os.getenv(
    "GUILD_CHAT_BRIDGE_URL",
    "wss://verge-api.the-aquarium.com/v1/bridge/ws",
)
TICKET_TOOL_BOT_ID = 557628352828014614
LEGACY_WEBHOOK_URL = os.getenv("LEGACY_WEBHOOK_URL", "")
LEGACY_MESSAGE_ID = 1135537781574205520

TAQ_EMBED_COLOR = 0x94C1FF
LOG_CHANNEL_ID = BOT_LOG_CHANNEL_ID

# =============================================================================
# Game Data
# =============================================================================

rank_map = {'recruit': '', 'recruiter': '*', 'captain': '**', 'strategist': '***', 'chief': '****', 'owner': '*****'}
class_map = {'archer': '<:bow:966079566189842482>', 'hunter': '<:bow2:966079565791363162>',
             'assassin': '<:dagger:966079565770416138>', 'ninja': '<:dagger2:966079565770424400>',
             'shaman': '<:relik:966079565833326602>', 'skyseer': '<:relik2:966079565757820978>',
             'warrior': '<:spear:966079565782986852>', 'knight': '<:spear2:966079565703282799>',
             'mage': '<:wand:966079565564887062>', 'darkwizard': '<:wand2:966079565795573780>'}


discord_rank_roles = ['Starfish', '☆Reef', 'Manatee', '★Coastal Waters', 'Piranha', '★★ Azure Ocean',
                      'Angler', 'Swordfish', '★☆☆ Blue Sea',
                      'Hammerhead', '★★☆Deep Sea', 'Sailfish', '★★★Dark Sea', 'Dolphin', 'Narwhal',
                      '★★★★Abyss Waters', '🛡️MODERATOR⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀', '🛡️SR. MODERATOR⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀', '✫✪✫ Hydra - Leader']

discord_ranks = {
    'Starfish': {
        'in_game_rank': 'RECRUIT',
        'stars': '',
        'color': '#f8b01f',
        'image': 'starfish',
        'roles': ['Starfish', '☆Reef']
    },
    'Manatee': {
        'in_game_rank': 'RECRUITER',
        'stars': '*',
        'color': '#ffe226',
        'image': 'manatee',
        'roles': ['Manatee', '★Coastal Waters']
    },
    'Piranha': {
        'in_game_rank': 'CAPTAIN',
        'stars': '**',
        'color': '#aaf64a',
        'image': 'piranha',
        'roles': ['Piranha', '★★ Azure Ocean']
    },
    'Angler': {
        'in_game_rank': 'CAPTAIN',
        'stars': '**',
        'color': '#0bf6ef',
        'image': 'angler',
        'roles': ['Angler', '★★ Azure Ocean']
    },
    'Swordfish': {
        'in_game_rank': 'STRATEGIST',
        'stars': '***',
        'color': '#18baf1',
        'image': 'swordfish',
        'roles': ['Swordfish', '★☆☆ Blue Sea']
    },
    'Hammerhead': {
        'in_game_rank': 'STRATEGIST',
        'stars': '***',
        'color': '#396aff',
        'image': 'hammerhead',
        'roles': ['Hammerhead', '★★☆Deep Sea', '🛡️MODERATOR⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀']
    },
    'Sailfish': {
        'in_game_rank': 'STRATEGIST',
        'stars': '***',
        'color': '#9e6bff',
        'image': 'sailfish',
        'roles': ['Sailfish', '★★★Dark Sea', '🛡️MODERATOR⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀']
    },
    'Dolphin': {
        'in_game_rank': 'CHIEF',
        'stars': '****',
        'color': '#e66bff',
        'image': 'dolphin',
        'roles': ['Dolphin', '★★★Dark Sea', '🛡️MODERATOR⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀']
    },
    'Narwhal': {
        'in_game_rank': 'CHIEF',
        'stars': '****',
        'color': '#eb2279',
        'image': 'narwhal',
        'roles': ['Narwhal', '★★★★Abyss Waters', '🛡️MODERATOR⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀', '🛡️SR. MODERATOR⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀']
    },
    'Hydra': {
        'in_game_rank': 'OWNER',
        'stars': '*****',
        'color': '#b01444',
        'image': 'hydra',
        'roles': ['✫✪✫ Hydra - Leader', '🛡️MODERATOR⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀', '🛡️SR. MODERATOR⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀']
    }
}

minecraft_colors = {"BLACK": (25, 25, 25),
              "GRAY": (76, 76, 76),
              "SILVER": (153, 153, 153),
              "WHITE": (255, 255, 255),
              "PINK": (242, 127, 165),
              "MAGENTA": (178, 76, 216),
              "PURPLE": (127, 63, 178),
              "BLUE": (51, 76, 178),
              "CYAN": (76, 127, 153),
              "LIGHT_BLUE": (102, 153, 216),
              "GREEN": (102, 127, 51),
              "LIME": (127, 204, 25),
              "YELLOW": (229, 229, 51),
              "ORANGE": (216, 127, 51),
              "BROWN": (102, 76, 51),
              "RED": (153, 51, 51)}

minecraft_banner_colors = {"BLACK": (20, 21, 25),
                           "GRAY": (76, 76, 76),
                           "SILVER": (142, 142, 134),
                           "WHITE": (233, 233, 233),
                           "PINK": (237, 141, 170),
                           "MAGENTA": (189, 68, 179),
                           "PURPLE": (120, 42, 172),
                           "BLUE": (53, 56, 157),
                           "CYAN": (76, 127, 153),
                           "LIGHT_BLUE": (58, 175, 217),
                           "GREEN": (84, 109, 27),
                           "LIME": (112, 185, 25),
                           "YELLOW": (248, 199, 39),
                           "ORANGE": (239, 118, 20),
                           "BROWN": (114, 71, 40),
                           "RED": (161, 38, 34)}

colours = {"0": '#000000',
           "1": '#0000AA',
           "2": '#00AA00',
           "3": '#00AAAA',
           "4": '#AA0000',
           "5": '#AA00AA',
           "6": '#FFAA00',
           "7": '#AAAAAA',
           "8": '#555555',
           "9": '#5555FF',
           "a": '#55FF55',
           "b": '#55FFFF',
           "c": '#FF5555',
           "d": '#FF55FF',
           "e": '#FFFF55',
           "f": '#FFFFFF'}

shadows = {"0": '#000000',
           "1": '#00002A',
           "2": '#002A00',
           "3": '#002A2A',
           "4": '#2A0000',
           "5": '#2A002A',
           "6": '#2A2A00',
           "7": '#2A2A2A',
           "8": '#151515',
           "9": '#15153F',
           "a": '#153F15',
           "b": '#153F3F',
           "c": '#3F1515',
           "d": '#3F153F',
           "e": '#3F3F15',
           "f": '#3F3F3F'}

wynn_ranks = {
    "champion": {"color": "#ffa214", "display": "CHAMPION"},
    "heroplus": {"color": "#bc3c7c", "display": "HERO+"},
    "hero": {"color": "#8b3f8c", "display": "HERO"},
    "vipplus": {"color": "#5a7dbf", "display": "VIP+"},
    "vip": {"color": "#44aa33", "display": "VIP"},
    "media": {"color": "#bf3399", "display": "MEDIA"},
    "admin": {"color": "#d11111", "display": "ADMIN"},
    "administrator": {"color": "#d11111", "display": "ADMIN"},
    "dev": {"color": "#d11111", "display": "DEVELOPER"},
    "web": {"color": "#d11111", "display": "WEB"},
    "owner": {"color": "#aa0000", "display": "OWNER"},
    "moderator": {"color": "#ff6a00", "display": "MODERATOR"},
    "art": {"color": "#00aaaa", "display": "ARTIST"},
    "builder": {"color": "#00aaaa", "display": "BUILDER"},
    "cmd": {"color": "#00aaaa", "display": "CMD"},
    "gm": {"color": "#00aaaa", "display": "GM"},
    "hybrid": {"color": "#00aaaa", "display": "HYBRID"},
    "item": {"color": "#00aaaa", "display": "ITEM"},
    "music": {"color": "#00aaaa", "display": "MUSIC"},
    "qa": {"color": "#00aaaa", "display": "QA"}
}

mythics = {
    "Corkian Insulator": "insulator.png",
    "Corkian Simulator": "simulator.png",
    "Boreal": "diamond_boots.png",
    "Crusade Sabatons": "diamond_boots.png",
    "Dawnbreak": "diamond_boots.png",
    "Galleon": "diamond_boots.png",
    "Moontower": "diamond_boots.png",
    "Resurgence": "diamond_boots.png",
    "Revenant": "diamond_boots.png",
    "Slayer": "diamond_boots.png",
    "Stardew": "diamond_boots.png",
    "Warchief": "diamond_boots.png",
    "Discoverer": "diamond_chestplate.png",
    "Az": "bow.thunder3.png",
    "Divzer": "bow.thunder3.png",
    "Epoch": "bow.basicgold.png",
    "Eschaton": "bow.fire3.png",
    "Freedom": "bow.multi3.png",
    "Grandmother": "bow.earth3.png",
    "Ignis": "bow.fire3.png",
    "Labyrinth": "bow.earth3.png",
    "Revolution": "bow.air3.png",
    "Spring": "bow.water3.png",
    "Stratiformis": "bow.air3.png",
    "Absolution": "relik.fire3.png",
    "Aftershock": "relik.earth3.png",
    "Fantasia": "relik.multi3.png",
    "Fate": "relik.earth3.png",
    "Hadal": "relik.water3.png",
    "Immolation": "relik.fire3.png",
    "Olympic": "relik.air3.png",
    "Resonance": "relik.basicgold.png",
    "Sunstar": "relik.thunder3.png",
    "Toxoplasmosis": "relik.earth3.png",
    "Transfiguration": "relik.air3.png",
    "Fatal": "wand.thunder3.png",
    "Gaia": "wand.earth3.png",
    "Halcyon": "wand.multi3.png",
    "Lament": "wand.water3.png",
    "Monster": "wand.fire3.png",
    "Pure": "wand.multi1.png",
    "Quetzalcoatl": "wand.air3.png",
    "Singularity": "wand.multi3.png",
    "Trance": "wand.fire3.png",
    "Warp": "wand.air3.png",
    "Archangel": "spear.air3.png",
    "Architect": "dagger.earth3.png",
    "Cataclysm": "dagger.thunder3.png",
    "Grimtrap": "dagger.earth3.png",
    "Hanafubuki": "dagger.air3.png",
    "Inferno": "dagger.fire3.png",
    "Nirvana": "dagger.water3.png",
    "Nullification": "dagger.basicgold.png",
    "Oblivion": "dagger.multi3.png",
    "Vengeance": "dagger.thunder3.png",
    "Weathered": "dagger.air3.png",
    "Alkatraz": "spear.earth1.png",
    "Apocalypse": "spear.fire3.png",
    "Ascendancy": "spear.fire3.png",
    "Bloodbath": "spear.earth3.png",
    "Collapse": "spear.multi3.png",
    "Convergence": "spear.multi3.png",
    "Guardian": "spear.fire3.png",
    "Hero": "spear.air3.png",
    "Idol": "spear.water3.png",
    "Restitution": "spear.thunder3.png",
    "Thrundacrack": "spear.thunder3.png",
    "Riptide": "wand.water3.png",
    "Pink Ward": "diamond_chestplate.png",
    "Orange Ward": "diamond_chestplate.png",
    "Green Ward": "diamond_chestplate.png",
    "Red Ward": "diamond_chestplate.png",
    "Blue Ward": "diamond_chestplate.png",
    "Purple Ward": "diamond_chestplate.png",
    "Yellow Ward": "diamond_chestplate.png"
}

claims = {
    "Corkus": {
        "hq": "Corkus City",
        "connections": [
            "Retrofitted Manufactory",
            "Corkus Castle",
            "Corkus City Crossroads",
            "Corkus Forest",
            "Picnic Pond"
        ],
    },
    "Sky Islands": {
        "hq": "Central Islands",
        "connections": [
            "Ahmsord",
            "Temple Island",
            "Ahmsord Outskirts",
            "Wybel Island",
            "Sky Island Ascent"
        ],
    },
    "Ragni": {
        "hq": "Nomads' Refuge",
        "connections": [
            "Farmers Settlement",
            "Ancient Waterworks",
            "Webbed Fracture",
            "Arachnid Woods",
            "Entrance to Nivla Woods"
        ],
    },
    "Canyon of the Lost": {
        "hq": "Bandit's Toll",
        "connections": [
            "Illuminant Path",
            "Canyon Walkway",
            "Wizard Tower",
            "Workshop Glade"
        ],
    },
    "Detlas": {
        "hq": "Mine Base Plains",
        "connections": [
            "Mining Base Camp",
            "Abandoned Mines Entrance",
            "Essren's Hut",
            "Plains Lake",
            "Silent Road",
            "Abandoned Mines"
        ],
    },
    "Desert": {
        "hq": "Almuj",
        "connections": [
            "Gloopy Cave",
            "Ruined Villa",
            "Almuj Slums",
            "Entrance to Almuj",
            "Dusty Pit"
        ],
    },
    "Silent Expanse": {
        "hq": "Toxic Drip",
        "connections": [
            "Paths of Sludge",
            "Toxic Caves",
            "Gateway to Nothing"
        ],
    },
    "Swamp": {
        "hq": "Bloody Trail",
        "connections": [
            "Lizardman Lake",
            "Overtaken Outpost",
            "Mangled Lake",
            "Forgotten Path",
            "Lizardman Camp",
            "Entrance to Olux"
        ],
    },
    "Kander": {
        "hq": "Cinfras Outskirts",
        "connections": [
            "Cinfras",
            "Dark Forest Village",
            "Talor Cemetery",
            "Fungal Grove",
            "Fallen Village"
        ],
    },
    "Ocean": {
        "hq": "Nodguj Nation",
        "connections": [
            "Dujgon Nation",
            "Icy Island",
            "Santa's Hideout",
            "Mage Island",
            "Durum Barley Islet",
            "Skien's Island"
        ],
    },
    "Wynn": {
        "hq": "Corrupted Warfront",
        "connections": [
            "Corrupted Orchard",
            "Detlas Suburbs",
            "Plains Lake",
            "Roots of Corruption",
            "Corrupted Road",
            "Akias Ruins"
        ],
    },
    # Fruma has two HQ spots; either one is the Fruma claim.
    "Fruma (Fort Tericen)": {
        "label": "Fruma",
        "hq": "Fort Tericen",
        "connections": [
            "Alder Understory",
            "Citadel's Shadow",
            "Hyloch",
            "Lake Rieke",
            "Feuding Houses"
        ],
    },
    "Fruma (Forts in Fall)": {
        "label": "Fruma",
        "hq": "Forts in Fall",
        "connections": [
            "Fort Torann",
            "Royal Dam",
            "The Frog Bog",
            "Espren",
            "The Lumbermill"
        ],
    }
}

# ---------------------------------------------------------------------------
# Application format templates
# ---------------------------------------------------------------------------

APPLICATION_FORMAT_MESSAGE = (
    "\U0001f4dd **Application format:**\n"
    "IGN: \n\n"
    "Timezone (in relation to gmt):\n\n"
    "Link to stats page (wynncraft.com/stats):\n\n"
    "Age (optional):\n\n"
    "Estimated playtime per day:\n\n"
    "Do you have any previous guild experience (name of the guild, rank, reason for leaving)?\n\n"
    "Are you interested in warring? If so, do you already have experience?\n\n"
    "What do you know about TAq?\n\n"
    "What would you like to gain from joining TAq?\n\n"
    "What would you contribute to TAq?\n\n"
    "Anything else you would like to tell us?  (optional)\n\n"
    "How did you learn about TAq/reference for application: "
)
