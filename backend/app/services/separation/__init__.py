from __future__ import annotations

import os
from typing import TYPE_CHECKING

from app.schemas import EngineInfo, SeparationEngineId
from app.services.separation.base import MockFastSeparationEngine, SeparationEngine

if TYPE_CHECKING:
    pass


def get_separation_engine(engine_id: SeparationEngineId) -> SeparationEngine:
    if os.environ.get("LAMINA_MOCK_SEPARATION") == "1":
        return MockFastSeparationEngine(engine_id=engine_id)
    if engine_id == "htdemucs_6s":
        from app.services.separation.htdemucs_engine import Htdemucs6sEngine

        return Htdemucs6sEngine()
    if engine_id == "bs_roformer_sw":
        from app.services.separation.bs_roformer_sw_engine import BsRoformerSwEngine

        return BsRoformerSwEngine()
    if engine_id == "roformer_hybrid":
        from app.services.separation.roformer_engine import RoformerHybridEngine

        return RoformerHybridEngine()
    raise ValueError(f"Unsupported separation engine: {engine_id}")


def list_engines() -> list[EngineInfo]:
    from app.services.separation.bs_roformer_sw_engine import BsRoformerSwEngine
    from app.services.separation.htdemucs_engine import Htdemucs6sEngine
    from app.services.separation.roformer_engine import RoformerHybridEngine

    engines: list[SeparationEngine] = [
        Htdemucs6sEngine(),
        BsRoformerSwEngine(),
        RoformerHybridEngine(),
    ]
    infos: list[EngineInfo] = []
    for engine in engines:
        available = engine.is_available()
        detail = "Ready" if available else engine.unavailable_reason()
        infos.append(EngineInfo(id=engine.engine_id, available=available, detail=detail))
    return infos
