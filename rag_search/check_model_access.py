"""Check which Entra token scope your Azure OpenAI / Foundry endpoint accepts.

Run this when a script fails with 401/403 or "invalid audience" while calling the
embedding or summary model. It uses the same .env settings and sign-in as the
numbered scripts, calls each configured deployment once with each token scope, and
prints which combination works. It changes nothing and prints no tokens or keys.

    .\\.venv\\Scripts\\python.exe .\\rag_search\\check_model_access.py

The two scopes are two names for the audience of the token:
  - cognitiveservices.azure.com : the long-standing Azure OpenAI scope (used by this repo)
  - ai.azure.com                : the audience used by the newer Foundry experience
"""

import os
import sys
from urllib.parse import urlparse

from azure.core.exceptions import AzureError
from azure.identity import (
    AzureCliCredential,
    DefaultAzureCredential,
    ManagedIdentityCredential,
    get_bearer_token_provider,
)
from dotenv import load_dotenv
from openai import APIError, APIStatusError, OpenAI

SCOPES = (
    "https://cognitiveservices.azure.com/.default",
    "https://ai.azure.com/.default",
)


def get_credential() -> AzureCliCredential | DefaultAzureCredential | ManagedIdentityCredential:
    """Same sign-in choice as the numbered scripts, from AZURE_AUTH_MODE."""
    mode = os.environ.get("AZURE_AUTH_MODE", "default")
    if mode == "managed":
        return ManagedIdentityCredential(client_id=os.environ.get("AZURE_CLIENT_ID"))
    if mode == "cli":
        return AzureCliCredential(process_timeout=60)  # az can be slow to start
    if mode != "default":
        sys.exit("AZURE_AUTH_MODE must be 'default', 'cli' or 'managed'")
    return DefaultAzureCredential()


def required(name: str) -> str:
    """Read a setting from .env/the environment, or stop with a clear message."""
    value = os.environ.get(name, "").strip()
    if not value:
        sys.exit(f"Set {name} in .env (or the environment) first.")
    return value


def describe_failure(error: Exception) -> str:
    """Turn an exception into one short line; never include tokens or request bodies."""
    if isinstance(error, APIStatusError):
        code = ""
        body = error.body
        if isinstance(body, dict):
            detail = body.get("error", body)
            if isinstance(detail, dict):
                code = str(detail.get("code") or detail.get("message") or "")[:120]
        return f"HTTP {error.status_code} {code}".strip()
    return type(error).__name__


def try_call(client: OpenAI, kind: str, deployment: str) -> str | None:
    """Make one tiny model call. Return None on success, or a short failure reason."""
    try:
        if kind == "embedding":
            client.embeddings.create(model=deployment, input=["access check"])
        else:
            client.responses.create(
                model=deployment, input="Reply with one word.", max_output_tokens=16, store=False
            )
    except (APIError, AzureError, OSError, ValueError) as error:
        return describe_failure(error)
    return None


def main() -> int:
    load_dotenv(".env", override=False)

    # Accept the resource root or its /openai/v1 URL, like the numbered scripts.
    endpoint = required("AZURE_OPENAI_ENDPOINT").rstrip("/").removesuffix("/openai/v1")
    host = urlparse(endpoint).hostname or ""
    deployments = [
        ("embedding", required("AZURE_OPENAI_EMBEDDING_DEPLOYMENT")),
        ("summary", required("AZURE_OPENAI_SUMMARY_DEPLOYMENT")),
    ]
    print(f"Endpoint host: {host}")
    print(f"Sign-in mode : {os.environ.get('AZURE_AUTH_MODE', 'default')}\n")

    works: dict[str, bool] = {}
    with get_credential() as credential:
        for scope in SCOPES:
            audience = scope.removesuffix("/.default")
            token_provider = get_bearer_token_provider(credential, scope)

            # Step 1: can this sign-in get a token for the audience at all?
            try:
                token_provider()
            except (AzureError, ValueError) as error:
                print(f"{audience}\n  token      : FAILED ({type(error).__name__})\n")
                works[scope] = False
                continue
            print(f"{audience}\n  token      : ok")

            # Step 2: does the endpoint accept that token for each deployment?
            all_ok = True
            with OpenAI(
                base_url=f"{endpoint}/openai/v1/", api_key=token_provider, max_retries=0
            ) as client:
                for kind, deployment in deployments:
                    problem = try_call(client, kind, deployment)
                    all_ok = all_ok and problem is None
                    print(f"  {kind:<11}: {'ok' if problem is None else 'FAILED - ' + problem}")
            works[scope] = all_ok
            print()

    cognitive, foundry = (works[scope] for scope in SCOPES)
    if cognitive and foundry:
        print("RESULT: both scopes work. Either is fine; this repo uses cognitiveservices.")
    elif cognitive:
        print("RESULT: use cognitiveservices.azure.com. This endpoint rejects ai.azure.com.")
    elif foundry:
        print("RESULT: only ai.azure.com works here. Tell the repo owner; it uses the other.")
    else:
        print("RESULT: neither scope worked, so the scope is not the problem. Check:")
        print("  - 401/403: your account needs 'Cognitive Services OpenAI User' on the resource")
        print("  - 404: AZURE_OPENAI_ENDPOINT or a deployment name in .env is wrong")
        print("  - token FAILED: sign in again (az login) or set AZURE_AUTH_MODE=cli")
    return 0 if cognitive else 1


if __name__ == "__main__":
    sys.exit(main())
