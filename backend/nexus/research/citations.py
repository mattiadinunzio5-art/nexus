"""Fonti bibliografiche: validazione formale, verifica opzionale, formattazione.

Regola: NEXUS non inventa riferimenti. I metadati provengono dall'utente o da
un registro esterno interrogato su richiesta (Crossref per i DOI). Una fonte
resta "non verificata" finché l'utente o il registro non la confermano.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import httpx

DOI_RX = re.compile(r"^10\.\d{4,9}/\S+$")


def normalize_doi(doi: str) -> str:
    doi = doi.strip()
    doi = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", doi, flags=re.I)
    return doi


def valid_doi(doi: str) -> bool:
    return bool(DOI_RX.match(normalize_doi(doi)))


def valid_isbn(isbn: str) -> bool:
    digits = re.sub(r"[\s-]", "", isbn).upper()
    if len(digits) == 10 and re.fullmatch(r"\d{9}[\dX]", digits):
        total = sum((10 - i) * (10 if c == "X" else int(c)) for i, c in enumerate(digits))
        return total % 11 == 0
    if len(digits) == 13 and digits.isdigit():
        total = sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(digits))
        return total % 10 == 0
    return False


def valid_url(url: str) -> bool:
    return bool(re.match(r"^https?://[^\s/$.?#].[^\s]*$", url.strip(), re.I))


@dataclass
class RegistryResult:
    # found: il DOI esiste nel registro (NON significa che la scheda corrisponda: vedi compare_metadata)
    status: str  # found | not_found | unavailable
    note: str
    metadata: dict


CROSSREF_API = "https://api.crossref.org/works/"


def _years(msg: dict) -> list[int]:
    out = []
    for key in ("published-print", "published-online", "issued", "published"):
        parts = (msg.get(key) or {}).get("date-parts") or []
        if parts and parts[0] and parts[0][0]:
            y = int(parts[0][0])
            if y not in out:
                out.append(y)
    return out


def crossref_lookup(doi: str, timeout: float = 8.0, client: httpx.Client | None = None) -> RegistryResult:
    """Interroga Crossref. «found» dice solo che il DOI esiste: il confronto con la scheda è separato."""
    own = client is None
    client = client or httpx.Client(timeout=timeout, headers={"User-Agent": "NEXUS/0.1 (research platform)"})
    url = CROSSREF_API + normalize_doi(doi)
    try:
        r = client.get(url)
        if r.status_code == 404:
            return RegistryResult("not_found", "Crossref non conosce questo DOI.", {"registry_url": url})
        if r.status_code != 200:
            return RegistryResult("unavailable", f"Crossref ha risposto HTTP {r.status_code}.", {})
        msg = r.json().get("message", {})
        people = msg.get("author", []) or []
        authors = [" ".join(x for x in (a.get("given"), a.get("family")) if x) or a.get("name", "") for a in people]
        families = [a.get("family") or a.get("name", "") for a in people]
        years = _years(msg)
        meta = {
            "doi": msg.get("DOI", normalize_doi(doi)),
            "title": (msg.get("title") or [""])[0],
            "subtitle": (msg.get("subtitle") or [""])[0],
            "authors": [a for a in authors if a],
            "families": [f for f in families if f],
            "year": years[0] if years else None,
            "years": years,
            "container": (msg.get("container-title") or [""])[0],
            "short_container": (msg.get("short-container-title") or [""])[0],
            "publisher": msg.get("publisher", ""),
            "pages": msg.get("page", ""),
            "type": msg.get("type", ""),
            "url": msg.get("URL", "") or f"https://doi.org/{normalize_doi(doi)}",
            "licenses": [x.get("URL", "") for x in (msg.get("license") or []) if x.get("URL")],
            "registry": "Crossref",
            "registry_url": url,
        }
        return RegistryResult("found", "Il DOI esiste in Crossref.", meta)
    except httpx.HTTPError as exc:
        return RegistryResult("unavailable", f"Crossref non raggiungibile: {type(exc).__name__}", {})
    finally:
        if own:
            client.close()


# --- Confronto scheda ↔ registro -------------------------------------------------------------

FIELD_LABELS = {"doi": "DOI", "title": "titolo", "authors": "autori", "year": "anno", "container": "rivista"}


def _norm(t: str) -> str:
    import html
    import unicodedata

    t = unicodedata.normalize("NFKD", html.unescape(re.sub(r"<[^>]+>", "", t or "")))
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^\w\s]", " ", t.casefold())
    return re.sub(r"\s+", " ", t).strip()


def family_name(author: str) -> str:
    """Cognome da «Nome Cognome» o «Cognome, Nome»."""
    a = (author or "").strip()
    if not a:
        return ""
    if "," in a:
        return _norm(a.split(",", 1)[0])
    parts = _norm(a).split()
    return parts[-1] if parts else ""


def _title_match(local: str, meta: dict, local_authors: list[str] | None = None) -> str:
    from difflib import SequenceMatcher

    loc = _norm(local)
    cands = [_norm(meta.get("title", ""))]
    if meta.get("subtitle"):
        cands.append(_norm(f"{meta['title']} {meta['subtitle']}"))
    if ":" in (meta.get("title") or ""):
        # Titolo breve (senza sottotitolo) della stessa opera.
        cands.append(_norm(meta["title"].split(":", 1)[0]))
    # Capitoli di volumi: alcuni editori registrano il titolo con «(Autore) pagina» in coda,
    # es. «Notes on the Marshall Plan in Lombardy (Paolo Tedeschi) 59». Si toglie solo se tra
    # parentesi c'è un cognome degli autori del registro o della scheda.
    tail = re.match(r"^(.*\S)\s*\(([^()]+)\)\s*\d*\s*$", meta.get("title") or "")
    if tail:
        names = {w for f in (meta.get("families") or []) for w in _norm(f).split()}
        names |= {w for a in (local_authors or []) for w in family_name(a).split()}
        if names & set(_norm(tail.group(2)).split()):
            cands.append(_norm(tail.group(1)))
    if loc in cands:
        return "match"
    best = max(SequenceMatcher(None, loc, c).ratio() for c in cands)
    return "match" if best >= 0.93 else "mismatch"


# --- EUR-Lex (atti dell'UE senza DOI): titolo e data dal registro Cellar dell'Ufficio delle pubblicazioni -----

CELLAR_SPARQL = "https://publications.europa.eu/webapi/rdf/sparql"
_CELEX = re.compile(r"CELEX(?::|%3A)+([0-9A-Z()]{6,20})", re.I)


def celex_of(*texts: str) -> str | None:
    """Il numero CELEX di un atto UE, se compare nell'URL o in un campo della scheda (es. «CELEX:31971D0066»)."""
    for t in texts:
        m = _CELEX.search(t or "")
        if m:
            return m.group(1).upper()
    return None


def eurlex_lookup(celex: str, timeout: float = 15.0, client: httpx.Client | None = None) -> RegistryResult:
    """Titoli (italiano e inglese) e data dell'atto dal registro Cellar. «found» dice solo che l'atto esiste."""
    own = client is None
    client = client or httpx.Client(timeout=timeout, headers={"User-Agent": "NEXUS/0.1 (research platform)"})
    q = ('PREFIX cdm: <http://publications.europa.eu/ontology/cdm#> SELECT ?title ?date ?lang WHERE { '
         f'?w cdm:resource_legal_id_celex "{celex}"^^<http://www.w3.org/2001/XMLSchema#string> . '
         'OPTIONAL { ?w cdm:work_date_document ?date } . ?e cdm:expression_belongs_to_work ?w . '
         '?e cdm:expression_uses_language ?lang . ?e cdm:expression_title ?title . '
         'FILTER(?lang IN (<http://publications.europa.eu/resource/authority/language/ITA>, '
         '<http://publications.europa.eu/resource/authority/language/ENG>)) } LIMIT 6')
    url = f"https://eur-lex.europa.eu/legal-content/IT/TXT/?uri=CELEX:{celex}"
    try:
        r = client.get(CELLAR_SPARQL, params={"query": q}, headers={"Accept": "application/sparql-results+json"})
    except httpx.HTTPError as exc:
        return RegistryResult("unavailable", f"Registro EUR-Lex non raggiungibile ({type(exc).__name__}): riprova più tardi.", {})
    finally:
        if own:
            client.close()
    if r.status_code != 200:
        return RegistryResult("unavailable", f"Registro EUR-Lex: risposta HTTP {r.status_code}.", {})
    rows = r.json().get("results", {}).get("bindings", [])
    if not rows:
        return RegistryResult("not_found", f"Nessun atto con numero CELEX {celex} nel registro EUR-Lex.", {"registry_url": url})
    titles = list(dict.fromkeys(b["title"]["value"] for b in rows if b.get("title")))
    date = next((b["date"]["value"] for b in rows if b.get("date")), "")
    return RegistryResult("found", "Atto trovato nel registro EUR-Lex.", {
        "registry": "EUR-Lex (Cellar)", "registry_url": url, "celex": celex, "titles": titles, "title": titles[0] if titles else "",
        "year": int(date[:4]) if date[:4].isdigit() else None, "date": date})


def compare_eurlex(src, meta: dict) -> dict:
    """Confronto della scheda con l'atto EUR-Lex: titolo (parole in comune, in qualunque ordine) e anno."""
    def words(t: str) -> set[str]:
        return {w for w in _norm(t).split() if len(w) > 2 and not w.isdigit()}

    fields: dict[str, dict] = {"celex": {"status": "match", "local": meta.get("celex"), "registry": meta.get("celex"), "label": "numero CELEX"}}
    loc = words(src.title or "")
    best, best_t = 0.0, meta.get("title", "")
    for t in meta.get("titles") or [meta.get("title", "")]:
        reg = words(t)
        if loc and reg:
            score = len(loc & reg) / len(loc | reg)
            if score > best:
                best, best_t = score, t
    fields["title"] = {"status": "match" if best >= 0.6 else ("missing_local" if not loc else "mismatch"),
                       "local": src.title, "registry": best_t, "label": "titolo"}
    y = meta.get("year")
    if not y:
        fields["year"] = {"status": "missing_registry", "local": src.year, "registry": None, "label": "anno"}
    elif not src.year:
        fields["year"] = {"status": "missing_local", "local": None, "registry": y, "label": "anno"}
    else:
        fields["year"] = {"status": "match" if int(src.year) == int(y) else "mismatch", "local": src.year, "registry": y, "label": "anno"}
    return fields


def compare_metadata(src, meta: dict) -> dict:
    """Confronta campo per campo DOI, titolo, autori, anno e rivista.

    Ogni campo: match | mismatch | missing_local (manca nella scheda) | missing_registry (manca nel registro).
    """
    fields: dict[str, dict] = {}

    def put(name: str, status: str, local, registry):
        fields[name] = {"status": status, "local": local, "registry": registry, "label": FIELD_LABELS[name]}

    reg_doi = (meta.get("doi") or "").lower()
    put("doi", "match" if reg_doi == normalize_doi(src.doi or "").lower() else "mismatch", src.doi, meta.get("doi"))

    if not meta.get("title"):
        put("title", "missing_registry", src.title, "")
    else:
        put("title", _title_match(src.title, meta, src.authors), src.title, meta["title"])

    local_auth = [a for a in (src.authors or []) if _norm(a) not in ("et al", "aa vv", "")]
    reg_fam = [_norm(f) for f in meta.get("families") or []]
    if not reg_fam:
        put("authors", "missing_registry" if local_auth else "match", local_auth, meta.get("authors") or [])
    elif not local_auth:
        put("authors", "missing_local", [], meta.get("authors"))
    else:
        loc_fam = [family_name(a) for a in local_auth]
        reg_set = {w for f in reg_fam for w in f.split()}
        ok = all(any(w in reg_set for w in f.split()) for f in loc_fam) and any(w in reg_fam[0].split() for w in loc_fam[0].split())
        put("authors", "match" if ok else "mismatch", local_auth, meta.get("authors"))

    years = meta.get("years") or ([meta["year"]] if meta.get("year") else [])
    if not years:
        put("year", "missing_registry" if src.year else "match", src.year, None)
    elif not src.year:
        put("year", "missing_local", None, years[0])
    else:
        put("year", "match" if src.year in years else "mismatch", src.year, years[0])

    reg_c = [c for c in (meta.get("container"), meta.get("short_container")) if c]
    if not reg_c:
        if src.container:
            put("container", "missing_registry", src.container, "")
    elif not src.container:
        put("container", "missing_local", "", reg_c[0])
    else:
        lc = _norm(src.container)
        put("container", "match" if any(lc == _norm(c) or lc in _norm(c) or _norm(c) in lc for c in reg_c) else "mismatch",
            src.container, reg_c[0])
    return fields


ESSENTIAL = ("title", "authors", "year")


def registry_verdict(fields: dict) -> tuple[str, str]:
    """Stato della scheda dopo il confronto. Una scheda con un campo discordante non è MAI verificata."""
    mism = [f["label"] for f in fields.values() if f["status"] == "mismatch"]
    missing = [f["label"] for k, f in fields.items() if f["status"] == "missing_local"]
    if mism:
        note = ("Riferimento trovato nel registro ma metadati discordanti: " + ", ".join(mism)
                + ". Correggi la scheda (o il DOI) e ripeti la verifica.")
        return "registry_mismatch", note
    if any(fields.get(k, {}).get("status") == "missing_local" for k in ESSENTIAL):
        return "registry_incomplete", ("Riferimento trovato e nessuna discordanza, ma alla scheda mancano: " + ", ".join(missing)
                                       + ". Completa i campi per poterla considerare verificata.")
    ok = [f["label"] for f in fields.values() if f["status"] == "match"]
    note = "Riferimento corrispondente: " + ", ".join(ok) + " confermati dal registro."
    if missing:
        note += " Campi non indicati nella scheda: " + ", ".join(missing) + "."
    return "verified_registry", note


def format_citation(src) -> str:
    """Formato autore-data (ispirato a Chicago/APA), costruito solo dai campi presenti."""
    authors = list(src.authors or [])
    if len(authors) > 3:
        a = f"{authors[0]} et al."
    else:
        a = ", ".join(authors)
    parts = []
    parts.append(a or "[Autore non indicato]")
    parts.append(f"({src.year})" if src.year else "(s.d.)")
    title = src.title
    if src.source_type in ("article", "chapter") and src.container:
        parts.append(f"«{title}». {src.container}")
    else:
        parts.append(f"{title}")
    if src.publisher:
        parts.append(src.publisher)
    if src.pages:
        parts.append(f"pp. {src.pages}")
    if src.doi:
        parts.append(f"https://doi.org/{normalize_doi(src.doi)}")
    elif src.url:
        parts.append(src.url + (f" (consultato il {src.accessed_at})" if src.accessed_at else ""))
    text = ". ".join(p.rstrip(".") for p in parts if p) + "."
    return text


VERIFICATION_LABEL = {
    "unverified": "Fonte non verificata",
    "verified_user": "Controllata dall'utente sull'originale",
    "verified_registry": "Metadati confermati dal registro (contenuto non controllato)",
    "registry_mismatch": "DOI trovato ma metadati discordanti",
    "registry_incomplete": "DOI trovato, scheda incompleta",
    "not_found": "Identificativo non trovato nel registro",
}


# --- Fonti senza DOI né CELEX: ISBN (Open Library) e pagina originale (URL) ----------------------------------------


def _public_host(host: str) -> bool:
    """Solo indirizzi pubblici: niente rete interna del server (localhost, 10.x, 169.254.x…)."""
    import ipaddress
    import socket

    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError):
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False
    return bool(infos)


def isbn_lookup(isbn: str, timeout: float = 10.0, client: httpx.Client | None = None) -> RegistryResult:
    """Titolo e anno del libro dal catalogo gratuito Open Library."""
    code = re.sub(r"[^0-9Xx]", "", isbn or "")
    if len(code) not in (10, 13):
        return RegistryResult("not_found", f"ISBN «{isbn}» non valido: servono 10 o 13 cifre.", {})
    own = client is None
    client = client or httpx.Client(timeout=timeout, headers={"User-Agent": "NEXUS/0.1 (research platform)"}, follow_redirects=True)
    url = f"https://openlibrary.org/isbn/{code}"
    try:
        r = client.get(url + ".json")
    except httpx.HTTPError as exc:
        return RegistryResult("unavailable", f"Open Library non raggiungibile ({type(exc).__name__}): riprova più tardi.", {})
    finally:
        if own:
            client.close()
    if r.status_code == 404:
        return RegistryResult("not_found", f"Nessun libro con ISBN {code} in Open Library.", {"registry_url": url})
    if r.status_code != 200:
        return RegistryResult("unavailable", f"Open Library: risposta HTTP {r.status_code}.", {})
    d = r.json()
    ys = re.findall(r"\b(1[5-9]\d\d|20\d\d)\b", str(d.get("publish_date", "")))
    title = " ".join(x for x in (d.get("title", ""), d.get("subtitle", "")) if x)
    return RegistryResult("found", "Libro trovato in Open Library.", {
        "registry": "Open Library (ISBN)", "registry_url": url, "title": title, "titles": [title, d.get("title", "")],
        "year": int(ys[0]) if ys else None, "publisher": ", ".join(d.get("publishers") or [])})


def page_lookup(url: str, timeout: float = 12.0, client: httpx.Client | None = None, max_bytes: int = 2_000_000) -> RegistryResult:
    """Scarica la pagina indicata nella scheda e ne legge titolo e testo, per confrontarli con la scheda."""
    from html import unescape
    from urllib.parse import urljoin, urlparse

    own = client is None
    client = client or httpx.Client(timeout=timeout, headers={"User-Agent": "NEXUS/0.1 (research platform)"})
    cur = url.strip()
    try:
        for _ in range(4):
            u = urlparse(cur)
            if u.scheme not in ("http", "https") or not u.hostname or not _public_host(u.hostname):
                return RegistryResult("not_found", "L'URL della scheda non è un indirizzo pubblico raggiungibile.", {"registry_url": url})
            r = client.get(cur, follow_redirects=False)
            if r.is_redirect and r.headers.get("location"):
                cur = urljoin(cur, r.headers["location"])
                continue
            break
    except httpx.HTTPError as exc:
        return RegistryResult("unavailable", f"Pagina non raggiungibile ({type(exc).__name__}): riprova più tardi.", {})
    finally:
        if own:
            client.close()
    if r.status_code in (404, 410):
        return RegistryResult("not_found", f"La pagina indicata non esiste più (HTTP {r.status_code}).", {"registry_url": cur})
    if r.status_code != 200:
        return RegistryResult("unavailable", f"La pagina risponde HTTP {r.status_code}: controllala a mano.", {"registry_url": cur})
    ctype = r.headers.get("content-type", "")
    if "html" not in ctype and "text" not in ctype:
        return RegistryResult("unavailable", "La pagina è un file (es. PDF), non una pagina web: controllala sull'originale.", {"registry_url": cur})
    html = r.text[:max_bytes]
    title = unescape(re.sub(r"\s+", " ", (re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S) or [None, ""])[1])).strip()
    h1 = unescape(re.sub(r"<[^>]+>|\s+", " ", (re.search(r"<h1[^>]*>(.*?)</h1>", html, re.I | re.S) or [None, ""])[1])).strip()
    text = unescape(re.sub(r"\s+", " ", re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", html, flags=re.I | re.S)))
    return RegistryResult("found", "Pagina raggiungibile.", {
        "registry": "Pagina originale (URL)", "registry_url": cur, "title": title or h1, "titles": [t for t in (title, h1) if t],
        "text": text[:20000]})


def compare_page(src, meta: dict) -> dict:
    """Titolo della scheda nella pagina (≥ 60% delle parole) e anno citato nella pagina."""
    def words(t: str) -> set[str]:
        return {w for w in _norm(t).split() if len(w) > 2 and not w.isdigit()}

    loc = words(src.title or "")
    hay = words(" ".join(meta.get("titles") or []) + " " + meta.get("text", ""))
    share = len(loc & hay) / len(loc) if loc else 0.0
    fields = {"title": {"status": "missing_local" if not loc else ("match" if share >= 0.6 else "mismatch"),
                        "local": src.title, "registry": meta.get("title", ""), "label": "titolo"}}
    if not src.year:
        fields["year"] = {"status": "missing_local", "local": None, "registry": None, "label": "anno"}
    else:
        found = str(src.year) in meta.get("text", "") or str(src.year) in meta.get("title", "")
        fields["year"] = {"status": "match" if found else "missing_registry", "local": src.year,
                          "registry": src.year if found else None, "label": "anno"}
    return fields
