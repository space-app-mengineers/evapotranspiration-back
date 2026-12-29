"""Application settings, read from environment variables."""

import dataclasses
import os

ET_MODELS = ("tseb", "energy_balance")


@dataclasses.dataclass(frozen=True)
class Settings:
    """Backend settings.

    Attributes:
        et_model: Evapotranspiration model, one of `ET_MODELS`.
        demo_mode: Serve synthetic data instead of querying Earth Engine.
        ee_project: Google Cloud project registered for Earth Engine.
        ee_service_account_key: JSON key of a service account, for servers.
            Empty to use the login of `earthengine authenticate`.
        cors_origins: Browser origins allowed to call the API.
    """

    et_model: str = "tseb"
    demo_mode: bool = False
    ee_project: str = ""
    ee_service_account_key: str = dataclasses.field(default="", repr=False)
    cors_origins: tuple[str, ...] = ("http://localhost:3000",)

    def __post_init__(self):
        if self.et_model not in ET_MODELS:
            raise ValueError(
                f"ET_MODEL must be one of {ET_MODELS}, got {self.et_model!r}"
            )
        if not self.demo_mode and not self.ee_project:
            raise ValueError("Set EE_PROJECT, or DEMO_MODE=true for fake data")

    @classmethod
    def from_env(cls) -> "Settings":
        """Builds the settings from the process environment."""
        origins = os.environ.get(
            "CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000"
        )
        return cls(
            et_model=os.environ.get("ET_MODEL", "tseb"),
            demo_mode=os.environ.get("DEMO_MODE", "").lower() == "true",
            ee_project=os.environ.get("EE_PROJECT", ""),
            ee_service_account_key=os.environ.get("EE_SERVICE_ACCOUNT_KEY", ""),
            cors_origins=tuple(o.strip() for o in origins.split(",")),
        )
