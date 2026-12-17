import httpx

from app.connectors.base import ConnectorError


def next_page_url(response: httpx.Response, api_base: str, provider: str) -> str:
    """Return the API's next Link URL, rejecting links that could leak a token."""
    link = response.links.get("next")
    if not link:
        return ""
    target = httpx.URL(link["url"])
    expected = httpx.URL(api_base)
    if (
        target.scheme != expected.scheme
        or target.host != expected.host
        or target.port != expected.port
    ):
        raise ConnectorError(f"{provider} returned a pagination link outside its API host")
    return str(target)
