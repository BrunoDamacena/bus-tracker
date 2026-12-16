import secrets
from collections.abc import Callable

from fastapi import Header, HTTPException, status


def admin_dependency(admin_token: str) -> Callable[[str], None]:
    def require_admin(x_admin_token: str = Header(alias="X-Admin-Token")) -> None:
        if not secrets.compare_digest(admin_token, x_admin_token):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required"
            )

    return require_admin
