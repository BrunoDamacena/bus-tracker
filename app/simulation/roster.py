from app.domain.models import StudentDefinition
from app.domain.tokens import hash_token
from app.simulation.route import MOCK_ROUTE, STEPS_PER_SEGMENT


def build_student_definition(
    student_id: str, name: str, parent_token: str, pickup_waypoint_index: int
) -> StudentDefinition:
    return {
        "id": student_id,
        "name": name,
        "parent_token_hash": hash_token(parent_token),
        "pickup_route_index": pickup_waypoint_index * STEPS_PER_SEGMENT,
        "dropoff_route_index": (len(MOCK_ROUTE) - 1) * STEPS_PER_SEGMENT,
    }


STUDENT_DEFINITIONS: tuple[StudentDefinition, ...] = (
    build_student_definition("student-1", "Ana", "ana-parent-token", 0),
    build_student_definition("student-2", "Bruno", "bruno-parent-token", 0),
    build_student_definition("student-3", "Carla", "carla-parent-token", 0),
    build_student_definition("student-4", "Diego", "diego-parent-token", 1),
    build_student_definition("student-5", "Elisa", "elisa-parent-token", 1),
    build_student_definition("student-6", "Felipe", "felipe-parent-token", 2),
    build_student_definition("student-7", "Gabriela", "gabriela-parent-token", 2),
    build_student_definition("student-8", "Hugo", "hugo-parent-token", 2),
    build_student_definition("student-9", "Isabela", "isabela-parent-token", 3),
    build_student_definition("student-10", "Joao", "joao-parent-token", 3),
)
