"""异常映射：业务错误统一返回 {code, message}，不泄露内部堆栈。"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.auth import AuthError
from app.services.rewrite import RewriteError


def install_handlers(app: FastAPI) -> None:
    @app.exception_handler(RewriteError)
    async def _rewrite_error(request: Request, exc: RewriteError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.code, "message": exc.message},
        )

    @app.exception_handler(AuthError)
    async def _auth_error(request: Request, exc: AuthError) -> JSONResponse:
        status = 500 if exc.code == "AUTH_MISCONFIGURED" else 401
        return JSONResponse(
            status_code=status,
            content={"code": exc.code, "message": exc.message},
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # 请求体结构错误（缺字段、多字段、类型不符）统一归为 422 INVALID_REQUEST。
        # 注意：exc.errors() 的 ctx.error 可能是异常对象，直接放进响应会导致
        # JSON 序列化失败（500）。这里只保留可序列化的字段。
        detail = [
            {
                "loc": [str(part) for part in err.get("loc", ())],
                "type": err.get("type", ""),
                "msg": err.get("msg", ""),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={"code": "INVALID_REQUEST", "message": "请求体不合法", "detail": detail},
        )
