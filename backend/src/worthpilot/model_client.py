import asyncio
import json
import time

import httpx
from openai import APIError, AsyncOpenAI
from pydantic import BaseModel, ValidationError

from worthpilot.adapters import SourceError
from worthpilot.config import Settings


async def request_structured(
    settings: Settings, schema: type[BaseModel], instructions: str, observation: dict
) -> tuple[BaseModel, dict]:
    serialized = json.dumps(observation, ensure_ascii=False, allow_nan=False)
    if len(serialized) > 60_000:
        raise SourceError("model_context_limit", "Model observation exceeds the local size limit")
    name, base_url, key = settings.model_connection()
    started = time.monotonic()
    try:
        async with asyncio.timeout(settings.model_timeout_seconds):
            async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as transport:
                async with AsyncOpenAI(
                    api_key=key,
                    base_url=base_url,
                    max_retries=0,
                    timeout=settings.model_timeout_seconds,
                    http_client=transport,
                ) as client:
                    async with client.responses.stream(
                        model=name,
                        instructions=instructions,
                        input=[{"role": "user", "content": serialized}],
                        store=False,
                        max_output_tokens=3072,
                        text={
                            "format": {
                                "type": "json_schema",
                                "name": schema.__name__,
                                "strict": True,
                                "schema": schema.model_json_schema(by_alias=True),
                            }
                        },
                    ) as stream:
                        try:
                            response = await stream.get_final_response()
                        except RuntimeError as error:
                            if str(error) != "Didn't receive a `response.completed` event.":
                                raise
                            raise SourceError(
                                "model_incomplete",
                                "Model response stream did not complete; no automatic retry",
                            ) from error
        if response.status != "completed":
            raise SourceError("model_incomplete", "Structured model output is incomplete")
        usage = response.usage
        receipt = {
            "duration_ms": int((time.monotonic() - started) * 1000),
            "input_tokens": usage.input_tokens if usage else None,
            "output_tokens": usage.output_tokens if usage else None,
            "total_tokens": usage.total_tokens if usage else None,
            "cost": None,
        }
        try:
            value = schema.model_validate_json(response.output_text)
        except ValidationError as error:
            invalid = SourceError(
                "model_invalid_output", "Structured model output violates constraints"
            )
            invalid.usage_receipt = receipt
            raise invalid from error
        return value, receipt
    except (APIError, httpx.HTTPError, TimeoutError) as error:
        raise SourceError(
            "model_failed", "Responses gateway call failed; no automatic retry"
        ) from error
