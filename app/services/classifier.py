from urllib.parse import urlsplit

from app.schemas import LinkType


_JOB_DOMAINS = (
    "gupy.io", "greenhouse.io", "lever.co", "jobs.ashbyhq.com", "workable.com",
    "solides.com.br", "inhire.app", "catho.com.br",
    "glassdoor.com", "glassdoor.com.br", "glassdoor.co.uk", "glassdoor.ca",
    "glassdoor.de", "glassdoor.fr", "glassdoor.com.au", "glassdoor.co.in",
    "glassdoor.es", "glassdoor.it", "glassdoor.ie", "glassdoor.nl",
    "glassdoor.sg", "glassdoor.com.mx",
)
_TECHNICAL_DOMAINS = (
    "github.com", "gitlab.com", "dev.to", "stackoverflow.com", "python.org",
    "programmingfonts.org", "arxiv.org", "roadmap.sh", "coursera.org", "udemy.com",
    "edx.org", "khanacademy.org", "freecodecamp.org", "scholar.google.com",
)
_BOOK_DOMAINS = (
    "goodreads.com", "skoob.com.br", "openlibrary.org", "books.google.com",
    "amazon.com", "amazon.com.br", "amazon.co.uk", "amazon.ca", "amazon.fr",
    "amazon.de", "amazon.es", "amazon.it", "amazon.nl", "amazon.se", "amazon.pl",
    "amazon.com.be", "amazon.com.au", "amazon.com.mx", "amazon.com.tr",
    "amazon.co.jp", "amazon.in", "amazon.sg", "amazon.ae", "amazon.sa",
    "amazon.eg", "amazon.cn", "amazon.ie", "amazon.co.za",
)
_TECHNICAL_BOOK_SEGMENTS = frozenset(
    (
        "computers", "computing", "computer-science", "computers-technology",
        "programming", "programacao", "programação", "programa%c3%a7%c3%a3o", "engenharia",
        "engineering", "technology", "tecnologia",
    )
)


def _matches_domain(host: str, domain: str) -> bool:
    return host == domain or host.endswith(f".{domain}")


def _matches_path(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(f"{prefix}/")


def classify_link(url: str) -> LinkType:
    """Classifica uma URL normalizada sem acessar o destino."""
    parts = urlsplit(url)
    host = (parts.hostname or "").rstrip(".")
    path = parts.path.lower()
    if (
        any(_matches_domain(host, domain) for domain in _JOB_DOMAINS)
        or (_matches_domain(host, "linkedin.com") and _matches_path(path, "/jobs"))
        or any(
            _matches_path(path, prefix) for prefix in ("/careers", "/carreiras", "/trabalhe-conosco")
        )
    ):
        return "vaga"
    if (
        host.endswith((".edu", ".edu.br", ".study"))
        or host.startswith(("docs.", "developer."))
        or any(_matches_domain(host, domain) for domain in _TECHNICAL_DOMAINS)
    ):
        return "tecnico"
    if any(_matches_domain(host, domain) for domain in _BOOK_DOMAINS):
        return "tecnico" if _TECHNICAL_BOOK_SEGMENTS.intersection(path.split("/")) else "livro"
    return "outro"
