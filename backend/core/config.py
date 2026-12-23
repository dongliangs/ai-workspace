
# 从pydantic_setting 中导入 BaseSetting.
#

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, SecretStr

# Setting 是整个项目的配置类。
#
class Settings(BaseSettings):
    #Pydantic setting 会自动读取环境变量 DATABASE_URL
    database_url: str

    # jwt生成和验证的时候需要使用这个秘钥
    jwt_secret_key: str
    # JWT Token 的有效时间，单位：分钟
    access_token_expire_minutes: int = 60

    # 前端使用 RSA 公钥加密密码，后端启动时从该文件加载固定私钥。
    # 生产环境建议挂载到 /run/secrets/auth_rsa_private_key.pem。
    rsa_private_key_path: str = "secrets/auth_rsa_private_key.pem"
    # 私钥文件如果使用口令加密，通过该配置提供口令；普通 PEM 保持为空。
    rsa_private_key_password: SecretStr | None = None

    deepseek_api_key: str
    deepseek_model: str = "deepseek-flash"
    # 只对官方 Flash 生效。关闭此开关可恢复原模型默认推理和 Responses 路径。
    deepseek_fast_reply: bool = True
    deepseek_base_url: str = "https://api.deepseek.com"

    # ---- LLM 调用可靠性配置 ----
    # 单次请求（非流式响应或建立流式连接）的最长等待时间，单位：秒。
    llm_request_timeout_seconds: float = Field(default=60.0, gt=0)
    # 流式响应两次数据片之间的最大空闲时间。超过该时间视为上游卡死，
    # 主动关闭连接并按普通超时处理，避免 SSE 长时间没有任何反馈。
    llm_stream_idle_timeout_seconds: float = Field(default=30.0, gt=0)
    # 单次流式生成的总时长上限，单位：秒。即使上游持续缓慢输出，
    # 也不能无限占用连接和服务器资源。
    llm_stream_total_timeout_seconds: float = Field(default=300.0, gt=0)
    # 上游调用失败后的最大重试次数（不包含第一次正式调用）。
    llm_max_retries: int = Field(default=2, ge=0)
    # 指数退避的基础等待时间和最大等待时间，单位：秒。
    llm_retry_base_delay_seconds: float = Field(default=0.5, ge=0)
    llm_retry_max_delay_seconds: float = Field(default=4.0, ge=0)
    # 连续多少次完整调用失败后打开熔断器。
    llm_circuit_failure_threshold: int = Field(default=5, ge=1)
    # 熔断器冷却时间，冷却结束后才会放行半开探测请求。
    llm_circuit_recovery_timeout_seconds: float = Field(default=30.0, gt=0)
    # 半开状态下允许同时通过的最大探测请求数。
    llm_circuit_half_open_max_calls: int = Field(default=1, ge=1)

    # ---- Agent 联网搜索配置 ----
    # 当前实现使用 Tavily Search API。业务层只允许访问该固定地址，
    # 不接受 LLM 传入的任意 URL，避免 SSRF 和任意内网探测。
    web_search_provider: str = "tavily"
    # 未配置时应用仍可启动，仅在 Agent 调用 web_search 时返回配置缺失提示。
    web_search_api_key: SecretStr | None = None
    web_search_base_url: str = "https://api.tavily.com/search"
    # 单次搜索请求超时时间，单位：秒。
    web_search_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    # 默认返回条数。实际调用还会再次限制在 1-10 条，防止上下文过长。
    web_search_max_results: int = Field(default=5, ge=1, le=10)
    # 可重试故障的额外重试次数及指数退避基础等待时间。
    web_search_max_retries: int = Field(default=1, ge=0, le=3)
    web_search_retry_base_delay_seconds: float = Field(default=0.5, ge=0)
    # 进程内 TTL + LRU 缓存。TTL=0 表示关闭缓存；多 worker 时各进程缓存独立。
    web_search_cache_ttl_seconds: float = Field(default=600.0, ge=0)
    web_search_cache_max_entries: int = Field(default=256, ge=1, le=5000)

    # ---- 文件上传配置 ----
    # 文件存储根目录（相对于项目根目录）
    upload_dir: str = "uploads"
    # 最大文件大小，单位 MB
    max_file_size_mb: int = 20
    # 允许的文件扩展名（小写，不含点）
    allowed_file_extensions: str = (
        "jpg,jpeg,png,gif,webp,"
        "pdf,txt,md,csv,"
        "xlsx,xls,"
        "doc,docx,"
        "ppt,pptx"
    )

    # ---- V0.3 RAG 知识库配置 ----
    # Embedding 模型名称（HuggingFace hub ID）
    embedding_model_name: str = "BAAI/bge-small-zh-v1.5"
    # Embedding 向量维度（bge-small-zh-v1.5 = 512）
    embedding_dim: int = 512
    # Milvus-lite 数据库文件路径
    milvus_db_path: str = "milvus_data.db"
    # Milvus collection 名称
    milvus_collection_name: str = "knowledge_chunks"
    # 文本分块大小（token 数）
    chunk_size: int = 600
    # 文本分块重叠（token 数）
    chunk_overlap: int = 100
    # 检索 Top-K
    retrieval_top_k: int = 5
    # 相似度阈值（低于此分数的结果被过滤）
    retrieval_score_threshold: float = 0.3
    # 同步索引任务的独立并发数与超时时间（单位：秒）
    rag_index_concurrency: int = Field(default=1, ge=1)
    rag_index_timeout_seconds: float = Field(default=300.0, gt=0)
    # 同步检索任务的独立并发数与超时时间（单位：秒）
    rag_retrieval_concurrency: int = Field(default=2, ge=1)
    rag_retrieval_timeout_seconds: float = Field(default=30.0, gt=0)
    # ---- 混合检索（BM25 关键词召回 + 向量召回）----
    hybrid_enabled: bool = True
    hybrid_candidate_k: int = 20
    rrf_k: int = 60
    rrf_dense_weight: float = 1.0
    rrf_keyword_weight: float = 1.0
    # ---- 召回后重排（CrossEncoder）----
    rerank_enabled: bool = True
    rerank_model_name: str = "BAAI/bge-reranker-base"
    rerank_candidate_k: int = 10
    rerank_score_threshold: float = 0.3
    reranker_cache_dir: str | None = None

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

#创建一个Setting 实例

# 其他文件也可以下：
#from app.core.config import setting

settings = Settings()
