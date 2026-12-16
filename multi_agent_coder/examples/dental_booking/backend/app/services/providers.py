from typing import List
from app.repositories.providers import create_provider, get_provider, list_providers
from app.schemas import ProviderCreate, ProviderResponse


def create_provider_service(provider: ProviderCreate) -> ProviderResponse:
    return create_provider(provider)


def get_provider_service(provider_id: int) -> ProviderResponse:
    provider = get_provider(provider_id)
    if not provider:
        raise ValueError("Provider not found")
    return provider


def list_providers_service() -> List[ProviderResponse]:
    return list_providers()
