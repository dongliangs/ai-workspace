from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
# from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import true
from contextlib import asynccontextmanager
#导入auth路由
#router就是在 auth.py 中创建的APIRouter
from schemas.common import ApiResponse
from api.auth import router as auth_router
from api.conversation import router as conversation_router
from api.file import router as file_router
from api.agent import router as agent_router
from api.knowledge_base import router as knowledge_base_router
from api.document import router as document_router
from api.knowledge_chat import router as knowledge_chat_router
from api.generation import router as generation_router
from api.telemetry import router as telemetry_router
from api.benchmarking import router as benchmarking_router
from benchmarking.runs import interrupt_unfinished_runs, stop_active_run
from agent.bootstrap import register_all_tools
from core.async_execution import shutdown_executors
from core.security import initialize_rsa_keys
#导入数据库engine
from db.session import engine

#导入 SQLALCHEMY base
from models.base import Base
#导入user 模型
from models.user import User
#导入 file 模型，确保 create_all 时建表
from models.file import File
#导入 V0.3 知识库模型，确保 create_all 时建表
from models.knowledge_base import KnowledgeBase
from models.document import KnowledgeDocument



#定义创建表的异步函数
async def create_tables():
    #建立数据库连接
    async with engine.begin() as conn:
        #创建对应的数据库表
        await conn.run_sync(Base.metadata.create_all)

#使用 lifespan 管理应用启动事件
@asynccontextmanager
async def lifespan(app: FastAPI):
    # 所有 worker 启动时加载同一份持久化私钥，配置错误时直接拒绝启动。
    initialize_rsa_keys()
    await create_tables()
    await interrupt_unfinished_runs()
    register_all_tools()  # 注册 Agent 工具到全局 registry
    # V0.3: 初始化 Milvus-lite collection
    from knowledge.vector_store import init_collection
    init_collection()
    try:
        yield
    finally:
        await stop_active_run()
        # 关闭应用时释放 RAG 线程池，避免后台线程继续持有资源。
        shutdown_executors()

app = FastAPI(lifespan=lifespan)

#把auth_router 注册到FastAPI. 加上前缀prefix="/api";
# 所有的auth接口签名自动加 /api
app.include_router(auth_router, prefix="/api")
app.include_router(conversation_router, prefix="/api")
app.include_router(file_router, prefix="/api")
app.include_router(agent_router, prefix="/api")
# V0.3 知识库路由
app.include_router(knowledge_base_router, prefix="/api")
app.include_router(document_router, prefix="/api")
app.include_router(knowledge_chat_router, prefix="/api")
app.include_router(generation_router, prefix="/api")
# 前端性能指标（TTFT）上报
app.include_router(telemetry_router, prefix="/api")
app.include_router(benchmarking_router, prefix="/api")

#统一处理HttpException
@app.exception_handler(HTTPException)
async def http_exception_handler(
        request: Request, exc: HTTPException
) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=jsonable_encoder(
            ApiResponse(
                code=exc.status_code,
                data=None,
                message=str(exc.detail),
            )
        ),
    )


# 统一处理请求参数校验错误
@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request,
    exc: RequestValidationError
):
    return JSONResponse(
        status_code=422,
        content=jsonable_encoder(
            ApiResponse(
                code=422,
                data=exc.errors(),
                message="请求参数校验失败"
            )
        )
    )

#统一处理未捕获异常
#防止服务器发生位置错误时
@app.exception_handler(Exception)
async def general_exception_handler(
    request: Request,
    exc: Exception
):
    return JSONResponse(
        status_code=500,
        content={
            "code": 500,
            "data": None,
            "message": "服务器内部错误",
        }
    )

#配置CORS中间件
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173","http://localhost:5174"],  # 开发环境通配
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # SSE 响应头中的生成 ID 需要显式暴露给浏览器 JavaScript，
    # 否则前端无法通过 response.headers 读取，只能依赖 start 事件兜底。
    expose_headers=["X-Generation-ID"],
)

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="127.0.0.1",
        port=8000,
        reload=True
    )
