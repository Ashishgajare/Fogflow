from dataclasses import dataclass
from enum import Enum
from typing import Any

from simulation.benchmark import BenchmarkManager
from simulation.database import SimulationDatabase
from simulation.engine import SimulationEngine
from real_world import RealWorldDataProvider


class OperatingMode(str, Enum):
    DEMO = "demo"
    REAL = "real"


class ModeAccessError(Exception):
    pass


@dataclass(frozen=True)
class DemoDataProvider:
    engine: SimulationEngine
    benchmarks: BenchmarkManager

    @property
    def name(self) -> str:
        return "demo_simulation"

    def status(self) -> dict[str, Any]:
        return {
            "provider": self.name,
            "status": "active",
            "integrations": {
                "simulation": "active",
                "benchmarks": "active",
            },
            "components": {
                "node_registry": "demo",
                "workload_generator": "demo",
                "telemetry": "demo",
                "execution_adapter": "simulated",
            },
        }


class ModeManager:
    SETTING_KEY = "active_mode"

    def __init__(
        self,
        database: SimulationDatabase,
        *,
        demo_provider: DemoDataProvider,
        real_provider: RealWorldDataProvider,
    ):
        self.database = database
        self.providers = {
            OperatingMode.DEMO: demo_provider,
            OperatingMode.REAL: real_provider,
        }

    def get_mode(self) -> OperatingMode:
        stored_mode = self.database.get_setting(self.SETTING_KEY)
        try:
            return OperatingMode(stored_mode)
        except ValueError as exc:
            raise RuntimeError(
                f"Stored operating mode is invalid: {stored_mode!r}."
            ) from exc

    def set_mode(self, mode: OperatingMode) -> OperatingMode:
        self.database.set_setting(self.SETTING_KEY, mode.value)
        return mode

    def active_provider(self) -> DemoDataProvider | RealWorldDataProvider:
        return self.providers[self.get_mode()]

    def require_demo_provider(self) -> DemoDataProvider:
        if self.get_mode() is not OperatingMode.DEMO:
            raise ModeAccessError(
                "This endpoint is available only in Demo Mode; switch modes to access simulation data."
            )
        return self.providers[OperatingMode.DEMO]

    def require_real_provider(self) -> RealWorldDataProvider:
        if self.get_mode() is not OperatingMode.REAL:
            raise ModeAccessError(
                "This endpoint is available only in Real-World Mode; switch modes to access real sensor data."
            )
        return self.providers[OperatingMode.REAL]

    def status(self) -> dict[str, Any]:
        mode = self.get_mode()
        provider_status = self.providers[mode].status()
        return {
            "mode": mode.value,
            "status": "active",
            **provider_status,
        }
