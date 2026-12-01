
import os

from dotenv import load_dotenv
from openai import OpenAI
from langchain_nvidia_ai_endpoints import NVIDIAEmbeddings

load_dotenv()


# NVIDIA API configuration
NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"

# Embedding model
NVIDIA_MODEL = os.getenv("NVIDIA_EMBEDDING_MODEL", "nvidia/nemotron-3.5-embed-1b")

# Chat model
NVIDIA_CHAT_MODEL = os.getenv(
    "NVIDIA_CHAT_MODEL",
    "meta/llama-3.3-70b-instruct"
)


def get_nvidia_client() -> OpenAI:
    """
    Create an OpenAI-compatible NVIDIA API client.

    Used for chat completions.
    """

    api_key = os.getenv("NVIDIA_API_KEY")

    if not api_key:
        raise ValueError(
            "NVIDIA_API_KEY is missing from .env"
        )

    return OpenAI(
        api_key=api_key,
        base_url=NVIDIA_BASE_URL,
        timeout=60.0
    )


def get_nvidia_embeddings() -> NVIDIAEmbeddings:
    """
    Create the NVIDIA embeddings client.

    Used for document and query embeddings.
    """

    api_key = os.getenv("NVIDIA_API_KEY")

    if not api_key:
        raise ValueError(
            "NVIDIA_API_KEY is missing from .env"
        )

    return NVIDIAEmbeddings(
        model=NVIDIA_MODEL,
        api_key=api_key,
        truncate="END"
    )
