"""Strips share/tracking identifiers from pasted links, keeping the parts that identify the video."""
import re
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

# Everything after "?" is tracking on these sites.
_DROP_ALL = ("instagram.com", "tiktok.com", "x.com", "twitter.com", "threads.net", "threads.com")
# These need some of the query to find the video; everything else is dropped.
_KEEP_ONLY = {
    "youtube.com": {"v", "list"},
    "youtu.be": {"list"},
    "facebook.com": {"v", "story_fbid", "id", "fbid"},
}
# Unknown sites: remove only parameters known to be tracking, since others may select the video.
_TRACKING = {"fbclid", "gclid", "dclid", "msclkid", "igsh", "igshid", "si", "feature", "mc_cid", "mc_eid",
             "ref_src", "ref_url", "share_id", "spm"}
_BARE_HOST = re.compile(r"^(www\.|m\.)?(youtube\.com|youtu\.be|instagram\.com|tiktok\.com|x\.com|twitter\.com|"
                        r"facebook\.com|vimeo\.com)/", re.I)


def _on(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def split_sources(text: str, is_file) -> list:
    """Pasted text to a list of clean links and file paths. Handles several links on one line and "look at this: <link>"
    share text. A line that is an existing file is kept whole, commas and all."""
    sources = []
    for line in (text or "").splitlines():
        line = line.strip().strip('"')
        if not line:
            continue
        if is_file(line):
            sources.append(line)
            continue
        found = re.findall(r"https?://[^\s,]+", line)
        sources += [clean_url(p) for p in (found or line.split(",")) if p.strip()]
    return sources


def clean_url(source: str) -> str:
    """Returns the link without tracking identifiers. Anything that is not a web link (a file path) is returned as is."""
    s = (source or "").strip()
    if _BARE_HOST.match(s):
        s = "https://" + s
    if not re.match(r"^https?://", s, re.I):
        return s
    parts = urlsplit(s)
    host = (parts.hostname or "").lower()
    query = parse_qsl(parts.query, keep_blank_values=True)
    if any(_on(host, d) for d in _DROP_ALL):
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    for domain, keep in _KEEP_ONLY.items():
        if _on(host, domain):
            kept = [(k, v) for k, v in query if k in keep]
            return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(kept), ""))
    kept = [(k, v) for k, v in query if k.lower() not in _TRACKING and not k.lower().startswith("utm_")]
    if len(kept) == len(query):
        return s
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(kept), parts.fragment))
