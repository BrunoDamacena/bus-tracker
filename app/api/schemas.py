from typing import Annotated

from pydantic import BaseModel, Field

from app.domain.buses import BUS_ID_PATTERN, DEFAULT_BUS_ID
from app.simulation.route import MOCK_ROUTE


class StudentInput(BaseModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    parent_token: str = Field(min_length=1)
    pickup_waypoint_index: int = Field(ge=0, le=len(MOCK_ROUTE) - 2)


class StartTripRequest(BaseModel):
    bus_id: str = Field(default=DEFAULT_BUS_ID, pattern=BUS_ID_PATTERN)
    # Omit to use the ten-student demo roster.
    students: Annotated[list[StudentInput], Field(min_length=1)] | None = None
