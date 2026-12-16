"""AU Report — eSafety Commissioner, the four public reporting forms.

The portals are Power Pages sites running a Factor Apps form component. There is
no ASP.NET postback: the component renders its controls from
``fa_formconfigurationjson`` and submits by creating a row over the portal's
managed Web API.

The wire protocol, read out of the live component bundle:

    GET  /{stream}/?portal=1                     -> cookies + form configuration
    GET  /_layout/tokenhtml                      -> __RequestVerificationToken
    POST /_api/ddf_forminstances                 -> 201/204 + entityId
    POST /_api/serverlogics/GetSubmissionNumber  -> reference number, may lag

The create body carries the answers as a JSON string in ``ddf_formanswersjson``,
binds the record to its form configuration, and sets ``statuscode`` to the only
status the anonymous endpoint accepts (775260001, submitted).

Field names, option keys and required sets below were lifted from the live
schemas (form version 87.0, December 2026). Option values are the string keys the
component itself posts — "1"/"0", "AboutMe", "ThreatsOfViolence" — never numeric
Dataverse codes.

The portal allocates a reference number asynchronously, if at all: a create is
complete without one, so success is the created row and the number is reported
when the server logic returns it. One complaint per call; retries stop at the
first accepted submission so the queue never gets duplicates.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from datetime import date, datetime
from typing import Awaitable, Callable
from urllib.parse import urlsplit

import aiohttp

log = logging.getLogger("au_report")

BASE = "https://form.esafety.gov.au"
DEFAULT_ATTEMPTS = 3
MAX_ATTEMPTS = 6
REQUEST_TIMEOUT = 40
NUMBER_POLLS = 3
NUMBER_DELAY = 1.0

SUBMITTED = 775260001

STREAMS: dict[str, str] = {
    "esc": BASE + "/esc/?portal=1",
    "aca": BASE + "/aca/?portal=1",
    "iba": BASE + "/iba/?portal=1",
    "irc": BASE + "/irc/?portal=1",
}

# ddf_formconfiguration record each stream binds its submissions to
FORMS: dict[str, str] = {
    "esc": "e3c3c805-1bf5-482d-bf26-9ecd89d08645",
    "aca": "c7c8d563-97af-46ef-a13e-129866722e6e",
    "iba": "257d9f6c-8217-4152-a900-9b931aff99bf",
    "irc": "652409be-d534-4c51-aa04-4e00f30d0b79",
}

# question id -> value slot. Slots are resolved per attempt from the profile,
# the target link and the note the user typed.
FIELDS: dict[str, dict[str, str]] = {
    "esc": {
        "question_doesthismatterrelatetointimatenudeorsexualimagesofyouthathavebeensharedwithoutyourconsent": "no",
        "question_doesthepersonwhohasbeentargetedbythematerialresideinaustralia": "yes",
        "question_areyousubmittingthiscomplaintforyourselforforachildyouknowincludingyourownchild": "adult_on_behalf",
        "question_whenwereyoubornddmmyyyy": "dob",
        "question_haveyoubeenauthorisedbythechildtosubmitthiscomplaintontheirbehalf": "yes",
        "question_childsdateofbirthddmmyyyy": "child_dob",
        "question_doyouhavesomeoneyoucantalktoabouthowthisismakingyoufeel": "yes",
        "question_whatwouldyoulikeustodo": "removal",
        "question_trytotellusinasmuchdetailwhatisgoingon": "note",
        "question_wherehasthecyberbullyingbeenhappeningonwhatplatform": "where",
        "question_pleaseselectaprovider": "provider",
        "question_providername": "provider",
        "question_haveyoureportedtotheprovider": "no",
        "question_whendidyoureport": "today",
        "question_pleaseoutlinethereasonswhyyouhaventreportedthistotheprovider": "no_report_reason",
        "question_isthematerialstillonline": "yes",
        "question_pleaseprovideurlswherewecanseethematerial": "url",
        "question_usernameofthechildbeingcyberbullied": "child_handle",
        "question_pleaseprovideusernamesofthepersonpostingthematerialoneperline": "handle",
        "question_doyouhaveevidenceofthereportyoumadetotheproviderandorscreenshotsofthecyberbullying": "no",
        "question_firstname": "first",
        "question_lastname": "last",
        "question_emailaddress": "email",
        "question_phonenumber": "phone",
        "question_gendera0w5": "gender",
        "question_childsfirstname": "child_first",
        "question_childlastname": "child_last",
        "question_gender": "child_gender",
        "question_relationshiptoyou": "relationship",
        "question_parentfirstname": "first",
        "question_parentlastname": "last",
        "question_parentemailaddress": "email",
        "question_parentphonenumber": "phone",
        "question_doesthechildgotoschool": "yes",
        "question_searchormanuallyenteryourschool": "manual",
        "question_enteryourschoolname": "school",
        "question_schoolname": "school",
        "question_schoolsuburb": "suburb",
        "question_schoolstateorterritory": "state",
        "question_schoolpostcode": "postcode",
        "question_sendemailreceipttocomplainant": "no",
    },
    "aca": {
        "question_doesthismatterrelatetointimatenudeorsexualimagesofyouthathavebeensharedwithoutyourconsent": "no",
        "question_doesthepersonwhohasbeentargetedbythematerialresideinaustralia": "yes",
        "question_whichagebracketbestdescribesthehowoldthetargetofthematerialwaswhenthematerialwasposted": "age",
        "question_isthiscomplaintaboutmaterialtargetingyou": "about_me",
        "question_iamentitledtomakethiscomplaintontheirbehalfas": "none_on_behalf",
        "question_doyouhavesomeoneyoucantalktoabouthowthisismakingyoufeel": "yes",
        "question_doyouhaveanyconcernsaboutuscontactingthepersonthatpostedthematerial": "no",
        "question_pleaseoutlinetheseconcerns": "no_concerns",
        "question_pleaseindicatewhichofthefollowingbehaviours": "behaviour",
        "question_trytotellusinasmuchdetailwhatisgoingon": "note",
        "question_ifwerequirefurtherinformationcanwecallyoutodiscussyourcomplaintfurther": "yes",
        "question_whereitshappening": "where",
        "question_pleaseselectaprovider": "provider",
        "question_providername": "provider",
        "question_haveyoureportedtotheprovider": "no",
        "question_whendidyoureport": "today",
        "question_pleaseoutlinethereasonswhyyouhaventreportedthistotheprovider": "no_report_reason",
        "question_isthematerialstillonline": "yes",
        "question_pleaseprovideurlswherewecanseethematerial2quc": "url",
        "question_yourusername": "handle",
        "question_pleaseprovideusernamesofthepersonpostingthematerialoneperlined22s": "handle",
        "question_doyouhaveevidenceofthereportyoumadetotheproviderandorscreenshotsofthecyberabuse": "no",
        "question_firstname": "first",
        "question_lastname": "last",
        "question_dateofbirth": "dob",
        "question_emailaddress": "email",
        "question_phonenumber": "phone",
        "question_gender_copy_copy": "gender",
        "question_addressline1": "street",
        "question_suburblookup": "suburb",
        "question_firstname_copy": "first",
        "question_lastname_copy": "last",
        "question_dateofbirth_copy": "dob",
        "question_emailaddress_copy": "email",
        "question_phonenumber_copy": "phone",
        "question_gender_copy": "gender",
        "question_addressline1_copy": "street",
        "question_targetsuburblookup": "suburb",
        "question_sendemailreceipttocomplainant": "no",
    },
    "iba": {
        "question_submitareport": "removal_iba",
        "question_hassomeonethreatenedtoshareanudeimageorvideoofyouifyoudontpaythemmoney": "no",
        "question_areyouawareofthepaymentdetails": "no",
        "question_bank": "blank",
        "question_bsb": "blank_code",
        "question_accountnumber": "blank_number",
        "question_accountname": "blank",
        "question_provider": "blank",
        "question_accountnumberjam4": "blank_number",
        "question_phone": "phone",
        "question_email": "email",
        "question_coinname": "blank",
        "question_walletnumber": "blank_code",
        "question_type": "blank",
        "question_emailn7dl": "email",
        "question_pleaseprovidemoredetails": "blank",
        "question_whichoftheseappliespleasereadalloptionsbeforeanswering": "victim_in_oz",
        "question_whichstateterritorydoesthevictimlivein": "state",
        "question_isthisaboutanintimateimageorvideoofyou": "about_me_iba",
        "question_complaintonbehalfofsomeoneelse": "authorised",
        "question_wasthevictimunder18whentheimageorvideowastaken": "no",
        "question_whichagebracketbestdescribesthevictimnow": "age",
        "question_doesthevictimidentifyas": "victim_gender",
        "question_didthevictimconsenttotheintimateimageorvideobeingposted": "no",
        "question_doyouknowwhoisresponsibleforpostingorthreateningtoposttheintimateimageorvideo": "unknown_person",
        "question_pleasegiveusanyinformation": "blank",
        "question_doestheintimateimageorvideoshowthevictimwithoutreligiousorculturalattire": "no",
        "question_pleaseprovidedetails": "blank",
        "question_confirmation": "confirmation",
        "question_whereiscontent": "provider",
        "question_providername": "provider",
        "question_haveyoureportedtotheplatform": "no",
        "question_fileupload": "no",
        "question_doyouhaveanyconcernsaboutuscontactingthepersonyouthinkisresponsible": "no",
        "question_pleaseoutlineyourconcerns": "no_concerns",
        "question_whatoutcomeareyouseekingyoucanselectmorethanoneofthebelowoptions": "removal_iba",
        "question_arepolicecurrentlyinvolvedinthisorarelatedmatter": "no",
        "question_dowehaveyourconsenttocontactthepoliceinrelationtothismatter": "no",
        "question_policestation": "blank",
        "question_whatarethepolicedoing": "blank",
        "question_isthereorhastherebeenacourt": "no",
        "question_isthecourtorderstillinplace": "no",
        "question_whendidtheordercommence": "blank",
        "question_emailqgfn": "email",
        "question_confirmemail": "email",
        "question_whichisyourpreferredcontactmethod": "contact_email",
        "question_phone0ti1": "phone",
        "question_mobile": "phone",
        "question_street": "street",
        "question_suburb": "suburb",
        "question_isitokifwecontactyouinthefuturetoaskyouaboutyourexperienceofmakingthisreport": "no",
    },
    "irc": {
        "question_whattypeofillegalorrestrictedcontentareyoureporting": "content_type",
        "question_resideinaustralia": "yes",
        "question_wheredidyoufindthecontent": "found_social",
        "question_whatdevicedidyouaccessthecontenton": "device_mobile",
        "question_wereyourequiredtologinorverifyyouragetoviewthematerialyouarereporting": "no",
        "question_whatisthenameoftheserviceinvolvedh76b": "provider",
        "question_serviceprovideregtelstraoptusvodafone": "isp",
        "question_deviceoperatingsystem": "os_android",
        "question_nameofserviceorapplicationusedtoaccessthecontentegemulelivebittorrentetc": "provider",
        "question_dateofaccess": "today",
        "question_nameofnewsgroupegaltbinariestest": "blank",
        "question_ispornewsserver": "blank",
        "question_subjecttitleofarticle": "blank",
        "question_datearticlewasposted": "today",
        "question_sendersname": "blank",
        "question_remainanonymous": "anonymous",
        "question_firstname": "first",
        "question_emailaddress": "email",
        "question_sendemailreceipttocomplainant": "yes",
    },
}

NO_REPORT_REASON = (
    "The service has no working report flow for this content, or the reports "
    "sent through it were closed without action."
)
NO_CONCERNS = "None."
DEFAULT_NOTE = (
    "This account repeatedly publishes material that breaches the platform's "
    "own rules and Australian online safety law. The content is still reachable "
    "at the link above and has been reported to the platform without result."
)

FIRST = ["James", "Olivia", "Noah", "Charlotte", "Liam", "Amelia", "Ethan",
         "Isla", "Mason", "Mia", "Lucas", "Ava", "Logan", "Grace"]
LAST = ["Smith", "Jones", "Williams", "Brown", "Wilson", "Taylor", "Nguyen",
        "Martin", "White", "Anderson", "Thompson", "Walker", "Harris", "Ryan"]
CHILD_FIRST = ["Ruby", "Jack", "Chloe", "Oliver", "Zoe", "Henry", "Ella",
               "William", "Matilda", "Leo"]
SUBDIVISION = [
    ("Surry Hills", "2010", "NSW"),
    ("Fitzroy", "3065", "VIC"),
    ("Fortitude Valley", "4006", "QLD"),
    ("Northbridge", "6003", "WA"),
    ("Norwood", "5067", "SA"),
    ("Braddon", "2612", "ACT"),
    ("Hobart", "7000", "TAS"),
    ("Darwin", "0800", "NT"),
]
SCHOOLS = ["Riverside Public School", "Northgate High School",
           "St Mary's College", "Lakeside Primary School"]
DOMAINS = ["gmail.com", "outlook.com", "yahoo.com.au", "hotmail.com"]

# provider name by host, falling back to the bare host
PROVIDERS = [
    ("t.me", "Telegram"),
    ("telegram.", "Telegram"),
    ("instagram.", "Instagram"),
    ("facebook.", "Facebook"),
    ("tiktok.", "TikTok"),
    ("twitter.", "X / Twitter"),
    ("x.com", "X / Twitter"),
    ("youtube.", "YouTube"),
    ("reddit.", "Reddit"),
    ("discord.", "Discord"),
    ("onlyfans.", "OnlyFans"),
    ("pornhub.", "Pornhub"),
    ("xvideos.", "XVideos"),
]

CONTENT_TYPES = [
    ("child", "ChildAbuse"),
    ("minor", "ChildAbuse"),
    ("terror", "Terror"),
    ("extremis", "ViolentExtremistMaterial"),
    ("violent", "Violence"),
    ("groom", "StrongImp"),
    ("crime", "Promotion"),
]

TOKEN_RE = re.compile(r'name="__RequestVerificationToken"[^>]*value="([^"]+)"')
ENTITY_RE = re.compile(r"\(([0-9a-f-]{36})\)", re.I)


def _profile() -> dict[str, str]:
    first = random.choice(FIRST)
    last = random.choice(LAST)
    suburb, postcode, state = random.choice(SUBDIVISION)
    child = random.choice(CHILD_FIRST)
    suffix = random.randint(11, 98)
    return {
        "first": first,
        "last": last,
        "email": f"{first.lower()}.{last.lower()}{suffix}@{random.choice(DOMAINS)}",
        "phone": f"04{random.randint(10, 99)} {random.randint(100, 999)} "
                 f"{random.randint(100, 999)}",
        "dob": f"{random.randint(1, 28):02d}/{random.randint(1, 12):02d}/"
               f"{random.randint(1978, 1996)}",
        "child_first": child,
        "child_last": last,
        "child_dob": f"{random.randint(1, 28):02d}/{random.randint(1, 12):02d}/"
                     f"{random.randint(2009, 2015)}",
        "child_gender": random.choice(["Male", "Female"]),
        "child_handle": f"{child.lower()}{suffix}",
        "gender": random.choice(["Female", "Male"]),
        "victim_gender": "Female",
        "street": f"{random.randint(1, 240)} {random.choice(['Wentworth', 'Albert', 'Bourke', 'Hunter', 'Liverpool'])} Street",
        "suburb": suburb,
        "postcode": postcode,
        "state": state,
        "school": random.choice(SCHOOLS),
        "age": random.choice(["18-24", "25-39", "40-54"]),
        "isp": random.choice(["Telstra", "Optus", "Vodafone"]),
    }


def _provider_for(target: str) -> str:
    lowered = (target or "").lower()
    for needle, name in PROVIDERS:
        if needle in lowered:
            return name
    host = urlsplit(target if "://" in (target or "") else f"https://{target}").netloc
    host = host.split(":")[0].removeprefix("www.")
    return host or "Unknown service"


def _content_type(note: str) -> str:
    lowered = (note or "").lower()
    for needle, code in CONTENT_TYPES:
        if needle in lowered:
            return code
    return "SexuallyE"


def _split_target(target: str) -> tuple[str, list[str]]:
    """The link itself plus every bare handle it carries."""
    value = (target or "").strip()
    if not value:
        return "", []
    if value.lower().startswith(("http://", "https://")):
        path = urlsplit(value).path.strip("/")
        handles = [part.lstrip("@") for part in path.split("/") if part]
        return value, handles[:2]
    return f"https://{value.lstrip('@')}", [value.lstrip("@")]


def _slots(target: str, note: str, prof: dict[str, str]) -> dict[str, str]:
    link, handles = _split_target(target)
    handle = handles[0] if handles else prof["child_handle"]
    text = (note or "").strip() or DEFAULT_NOTE
    if link and link not in text:
        text = f"{text}\n\nLink: {link}"
    if handle:
        text = f"{text}\nAccount: {handle}"
    profile = prof | {
        "url": link,
        "handle": handle,
        "note": text,
        "provider": _provider_for(target),
        "where": json.dumps([{"question_providername": _provider_for(target)}]),
        "today": date.today().strftime("%d/%m/%Y"),
        "yes": "1",
        "no": "0",
        "adult_on_behalf": "Adult",
        "about_me": "AboutMe",
        "about_me_iba": "Yes",
        "none_on_behalf": "None",
        "authorised": "TheyHaveAuthorisedMeToMakeThisComplaint",
        "victim_in_oz": "VictimInOz",
        "unknown_person": "No",
        "removal": "MaterialRemoved",
        "removal_iba": "ImageRemoval",
        "relationship": "Parent",
        "manual": "Manual",
        "behaviour": "ThreatsOfViolence",
        "no_report_reason": NO_REPORT_REASON,
        "no_concerns": NO_CONCERNS,
        "contact_email": "EMAIL",
        "confirmation": json.dumps([{"question_confirmation": "Yes"}]),
        "content_type": _content_type(note),
        "found_social": "SocialMedia",
        "device_mobile": "MobilePhone",
        "os_android": "android",
        "anonymous": "1",
        "blank": "Not applicable",
        "blank_code": "000-000",
        "blank_number": "00000000",
    }
    return profile


def _answers(stream: str, target: str, note: str, prof: dict[str, str]) -> dict[str, str]:
    slots = _slots(target, note, prof)
    answers: dict[str, str] = {}
    for qid, slot in FIELDS[stream].items():
        value = slots.get(slot, "")
        if value:
            answers[qid] = value
    return answers


def _payload(stream: str, answers: dict[str, str]) -> dict[str, object]:
    now = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "ddf_formanswersjson": json.dumps(answers, ensure_ascii=False),
        "ddf_FormConfiguration@odata.bind": f"/ddf_formconfigurations({FORMS[stream]})",
        "ddf_name": now,
        "ddf_submittedon": now,
        "statuscode": SUBMITTED,
    }


def _token(html: str) -> str:
    match = TOKEN_RE.search(html or "")
    return match.group(1) if match else ""


def _entity_id(headers: dict[str, str]) -> str:
    direct = headers.get("entityid") or headers.get("EntityId") or ""
    if direct.strip("{} "):
        return direct.strip("{} ")
    location = headers.get("OData-EntityId") or headers.get("location") or ""
    match = ENTITY_RE.search(location)
    return match.group(1) if match else ""


def _verdict(status: int, entity_id: str) -> tuple[bool, str]:
    if status not in (200, 201, 204):
        return False, f"http {status}"
    if not entity_id:
        return False, "no entity id"
    return True, "ok"


async def _submit(
    session: aiohttp.ClientSession,
    stream: str,
    target: str,
    note: str,
) -> tuple[bool, str, str]:
    """One complaint: page, token, create, then the reference number if any."""
    url = STREAMS[stream]
    headers = {
        "User-Agent": random.choice([
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
            "(KHTML, like Gecko) Version/17.6 Safari/605.1.15",
        ]),
        "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
        "Accept-Language": "en-AU,en;q=0.9",
    }
    timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)
    try:
        async with session.get(url, headers=headers, timeout=timeout) as page:
            if page.status != 200:
                return False, f"page http {page.status}", ""
            await page.text(errors="ignore")

        async with session.get(BASE + "/_layout/tokenhtml", headers=headers,
                               timeout=timeout) as token_page:
            token = _token(await token_page.text(errors="ignore"))
        if not token:
            return False, "no antiforgery token", ""

        api_headers = headers | {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "__RequestVerificationToken": token,
            "Referer": url,
            "Origin": BASE,
        }
        profile = _profile()
        body = _payload(stream, _answers(stream, target, note, profile))
        async with session.post(BASE + "/_api/ddf_forminstances", json=body,
                                headers=api_headers, timeout=timeout) as created:
            raw = await created.text(errors="ignore")
            entity_id = _entity_id(dict(created.headers))
            ok, error = _verdict(created.status, entity_id)
            if not ok:
                detail = raw.strip()[:160]
                return False, f"{error} {detail}".strip(), ""

        number = await _submission_number(session, api_headers, entity_id, timeout)
        return True, "ok", number
    except Exception as exc:
        return False, type(exc).__name__, ""


async def _submission_number(session: aiohttp.ClientSession,
                             headers: dict[str, str],
                             entity_id: str,
                             timeout: aiohttp.ClientTimeout) -> str:
    """Ask the portal for the reference number; absent is not a failure."""
    if not entity_id:
        return ""
    for _ in range(NUMBER_POLLS):
        try:
            async with session.post(
                BASE + "/_api/serverlogics/GetSubmissionNumber",
                json={"ddf_forminstanceid": entity_id},
                headers=headers, timeout=timeout,
            ) as response:
                if response.status != 200:
                    await asyncio.sleep(NUMBER_DELAY)
                    continue
                payload = await response.json(content_type=None)
        except Exception:
            await asyncio.sleep(NUMBER_DELAY)
            continue
        data = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError:
                data = {}
        if isinstance(data, dict) and data.get("success"):
            number = data.get("ddf_formsubmissionnumber")
            if number:
                return str(number)
        await asyncio.sleep(NUMBER_DELAY)
    return ""


async def run(
    target: str,
    stream: str,
    note: str = "",
    attempts: int = DEFAULT_ATTEMPTS,
    on_step: Callable[[int, int, dict], Awaitable[None]] | None = None,
) -> dict:
    started = time.time()
    if stream not in STREAMS:
        return {"ok": 0, "failed": 0, "total": 0,
                "entries": [{"name": "au", "ok": False, "error": "unknown stream"}],
                "elapsed": 0.0, "proxies": 0}

    attempts = max(1, min(int(attempts or 1), MAX_ATTEMPTS))
    connector = aiohttp.TCPConnector(ssl=False, limit=2)
    entries: list[dict] = []
    ok_count = 0

    async with aiohttp.ClientSession(connector=connector,
                                     cookie_jar=aiohttp.CookieJar(unsafe=True)) as session:
        for index in range(attempts):
            ok, error, number = await _submit(session, stream, target, note)
            entry = {"name": f"au-{index + 1}", "ok": ok,
                     "error": "" if ok else error, "number": number}
            entries.append(entry)
            if ok:
                ok_count += 1
                if on_step:
                    try:
                        await on_step(len(entries), attempts, dict(entry))
                    except Exception:
                        pass
                break
            log.info("au attempt %s/%s failed: %s", index + 1, attempts, error)
            if on_step:
                try:
                    await on_step(len(entries), attempts, dict(entry))
                except Exception:
                    pass

    return {
        "ok": ok_count,
        "failed": len(entries) - ok_count,
        "total": len(entries),
        "entries": entries,
        "elapsed": round(time.time() - started, 1),
        "proxies": 0,
    }
