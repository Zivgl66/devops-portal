"""One place that decides how the portal reaches Claude.

All three providers speak the Messages API, so callers use the same
`client.messages.create / .stream` code whichever is configured:

- litellm:   the LiteLLM proxy's Anthropic-compatible /v1/messages endpoint. The proxy maps
             PORTAL_LLM_MODEL (an alias) to Bedrock or anything else it routes to.
- anthropic: the Anthropic API directly.
- bedrock:   Amazon Bedrock directly (AWS credentials from the usual AWS chain);
             PORTAL_LLM_MODEL must then be a Bedrock ID such as anthropic.claude-opus-5-5.
"""

from anthropic import AsyncAnthropic, AsyncAnthropicBedrockMantle

from app.config import Settings

LLMClient = AsyncAnthropic | AsyncAnthropicBedrockMantle


def make_llm_client(settings: Settings) -> LLMClient:
    key = settings.llm_api_key.get_secret_value() or None
    match settings.llm_provider:
        case "litellm":
            if not settings.llm_base_url:
                raise ValueError("PORTAL_LLM_BASE_URL is required for the litellm provider")
            return AsyncAnthropic(base_url=settings.llm_base_url, api_key=key)
        case "anthropic":
            # key=None lets the SDK fall back to ANTHROPIC_API_KEY or an `ant auth login` profile
            return AsyncAnthropic(api_key=key)
        case "bedrock":
            return AsyncAnthropicBedrockMantle(aws_region=settings.aws_region)
