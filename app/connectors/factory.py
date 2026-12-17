import os

from app.connectors.github import GitHubConnector
from app.connectors.gitlab import GitLabConnector


def create_connector(source: str) -> GitHubConnector | GitLabConnector:
    if source == "github":
        return GitHubConnector.from_env()
    if source == "gitlab":
        return GitLabConnector.from_env()
    raise ValueError("source must be github or gitlab")


def configured_resource(source: str) -> str:
    """Validate one-provider configuration without opening an HTTP client."""
    if source == "github":
        resource = os.environ.get("GITHUB_REPOSITORY")
        token = os.environ.get("GITHUB_TOKEN")
    elif source == "gitlab":
        resource = os.environ.get("GITLAB_PROJECT")
        token = os.environ.get("GITLAB_TOKEN")
    else:
        raise ValueError("source must be github or gitlab")
    if not resource or not token:
        raise ValueError(f"{source.upper()} source configuration is incomplete")
    if source == "github" and len(resource.split("/")) != 2:
        raise ValueError("GITHUB_REPOSITORY must use owner/name format")
    return resource
