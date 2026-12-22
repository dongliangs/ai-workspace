"""Versioned, synthetic inputs and expected outputs for repeatable benchmarks."""
from dataclasses import dataclass
from typing import Literal

Mode = Literal["rag", "agent"]


@dataclass(frozen=True)
class Document:
    id: int
    title: str
    text: str


@dataclass(frozen=True)
class RagCase:
    id: str
    category: str
    question: str
    relevant: tuple[int, ...]
    answers: tuple[str, ...]


@dataclass(frozen=True)
class ToolStep:
    name: str
    arguments: dict
    output: dict
    document_id: int | None = None


@dataclass(frozen=True)
class AgentCase:
    id: str
    category: str
    task: str
    answer: str
    steps: tuple[ToolStep, ...]


@dataclass(frozen=True)
class Suite:
    mode: Mode
    version: str
    cases: tuple[RagCase, ...] | tuple[AgentCase, ...]


RAG_DOCUMENTS = (
    Document(1, "差旅报销", "差旅结束后，员工须在 15 个自然日内通过财务系统提交报销。"),
    Document(2, "办公用品采购", "办公用品采购申请须在 10 个工作日内由行政部门确认，采购审批与差旅报销独立。"),
    Document(3, "设备借用", "临时办公设备最长可借用 7 个自然日。续借需在到期前一个工作日申请。"),
    Document(4, "设备借用审核", "设备借用时长超过 3 个自然日时，必须由部门负责人批准。"),
    Document(5, "客户服务响应", "一级客户服务请求的首次响应时限为 30 分钟。二级请求为 4 小时。"),
    Document(6, "图书借阅", "纸质书最长可借阅 21 个自然日。续借一次可额外延长 7 个自然日。"),
    Document(7, "入职资料", "新员工应在入职前 2 个工作日提交入职资料，资料接收方为人事组。"),
    Document(8, "访客登记", "进入会议区的访客必须持有访客证。访客证有效期为 8 小时。"),
    Document(9, "订单退款", "退款申请批准后，款项会在 5 个工作日内按原支付渠道退回。"),
    Document(10, "培训预算", "内部培训单次补贴上限为 480 元。申请只限本季度内的课程。"),
)

RAG_CASES = (
    RagCase("rag-01", "单跳", "出差结束后最迟多少个自然日提交报销？只给数字。", (1,), ("15",)),
    RagCase("rag-02", "相似干扰项", "纸质书初次借阅期限最长多少个自然日？只给数字。", (6,), ("21",)),
    RagCase("rag-03", "多片段", "设备最长可借多少自然日、超过多少自然日必须审批？按这两个顺序用逗号连接数字。", (3, 4), ("7,3",)),
    RagCase("rag-04", "实体区分", "一级客户服务请求首次响应时限是多少分钟？只给数字。", (5,), ("30",)),
    RagCase("rag-05", "单位区分", "退款批准后几个工作日内到账？只给数字。", (9,), ("5",)),
    RagCase("rag-06", "改写查询", "大楼会议区的访客证多久失效？以小时为单位，只给数字。", (8,), ("8",)),
    RagCase("rag-07", "改写查询", "新同事需比报到日提前几个工作日交入职材料？只给数字。", (7,), ("2",)),
    RagCase("rag-08", "无答案", "设备遗失后的赔偿金额是多少元？只给数字。", (), ()),
    RagCase("rag-09", "无答案", "公司每月发薪日是几号？只给数字。", (), ()),
    RagCase("rag-10", "多片段", "办公用品采购确认时限与退款退回时限各是多少个工作日？按顺序用逗号连接数字。", (2, 9), ("10,5",)),
)


def calculation(expression: str, value: int | float) -> ToolStep:
    return ToolStep("calculator", {"expression": expression}, {"result": value})


def search(question: str, document_id: int) -> ToolStep:
    return ToolStep("knowledge_search", {"question": question}, {"found": True}, document_id)


AGENT_CASES = (
    AgentCase("agent-01", "单步计算", "调用计算器计算 (37+23)*4。将数值作为最终答案。",
              "240", (calculation("(37+23)*4", 240),)),
    AgentCase("agent-02", "多步依赖", "先单独调用计算器计算 28*17，再用第一次返回的数字调用第二次计算，表达式为该数字除以 4。输出第二步的数值。",
              "119", (calculation("28*17", 476), calculation("476/4", 119))),
    AgentCase("agent-03", "精确参数", "调用计算器，以 round(93.456,2) 为表达式完成四舍五入并返回数值。",
              "93.46", (calculation("round(93.456,2)", 93.46),)),
    AgentCase("agent-04", "无需工具", "请输出确认码 READY，无需调用工具。", "READY", ()),
    AgentCase("agent-05", "知识工具", "调用知识库工具，查询词使用「内部培训补贴上限」，返回金额（元），只给数字。",
              "480", (search("内部培训补贴上限", 10),)),
    AgentCase("agent-06", "跨工具串联", "先调用知识库工具，查询词使用「访客证有效期」；然后调用计算器，用检索到的小时数乘以 60，返回有效期的分钟数。",
              "480", (search("访客证有效期", 8), calculation("8*60", 480))),
    AgentCase("agent-07", "条件判断", "如果没有提供金额，请直接输出 NEED_AMOUNT，不要猜测或调用工具。当前没有提供金额。",
              "NEED_AMOUNT", ()),
)

SUITES = {
    "rag": Suite("rag", "rag-zh-v1", RAG_CASES),
    "agent": Suite("agent", "agent-zh-v1", AGENT_CASES),
}
