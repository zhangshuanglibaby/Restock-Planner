"""火山引擎通用模型流式适配器；不与向量模型复用配置。"""  # 地址与协议在取得实际接入参数后核对。
import json  # 解析第三方 SSE 事件的 JSON 负载。
from collections.abc import Iterator  # 声明模型增量输出的迭代类型。
import httpx  # 使用具备超时和流式响应支持的 HTTP 客户端。
from app.config import Settings  # 读取用户运行时提供的地址、模型和密钥。


class ChatFailure(Exception):  # 对外只传递受控、脱敏的故障原因。
    pass  # 不把供应商响应或密钥放进异常信息。


class VolcChat:  # 独立适配兼容聊天补全 SSE 的火山引擎通用模型。
    def __init__(self, settings: Settings):  # 不在源码中假定真实模型地址或 ID。
        self.settings = settings  # 配置缺失时延迟到实际调用前报告不可用。

    def stream(self, system: str, user: str, usage: dict | None = None) -> Iterator[str]:  # 可选的每请求字典收集模型用量，不在共享适配器上保存状态。
        if not all((self.settings.chat_url, self.settings.chat_model, self.settings.chat_api_key)):  # 不用预制答案代替缺少的配置。
            raise ChatFailure("火山引擎通用模型未配置")  # 返回明确且不包含凭据的故障。
        try:  # 第三方连接、协议或迭代故障均不能泄漏响应体。
            with httpx.Client(timeout=self.settings.chat_timeout_seconds) as client:  # 为连接和读取都设置受控超时。
                with client.stream("POST", self.settings.chat_url, headers={"Authorization": f"Bearer {self.settings.chat_api_key}", "Accept": "text/event-stream"}, json={"model": self.settings.chat_model, "stream": True, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}], **({"stream_options": {"include_usage": True}} if usage is not None else {})}) as response:  # 仅在诊断调用时要求供应商回传实际 token 用量。
                    response.raise_for_status()  # 非成功状态归入受控模型错误。
                    finished = False  # 必须收到完整的停止标志，不能把断流当完成。
                    usage_totals = {"input_tokens": 0, "output_tokens": 0}  # 跨流事件累计实际回传的 token 数据。
                    for line in response.iter_lines():  # 按 SSE 行处理，不假定网络分块边界。
                        if not line.startswith("data:"):  # 忽略心跳和事件元数据。
                            continue  # 只处理聊天补全的数据行。
                        data = line[5:].strip()  # 提取当前行的事件负载。
                        if data == "[DONE]":  # 兼容标准聊天补全流的终止标记。
                            if not finished:  # 只有先收到正常的结束原因才算完成。
                                raise ChatFailure("模型流提前中断")  # 拒绝不完整回答。
                            break  # 正常结束后不再读取其他事件。
                        payload = json.loads(data)  # 格式不合法时走受控协议错误。
                        if usage is not None:  # 只有本轮明确请求诊断时才记录模型响应元数据。
                            if isinstance(payload.get("model"), str):  # 实际响应可能标记所用模型。
                                usage["model"] = payload["model"]  # 使用响应实际模型而非猜测别名。
                            counters = payload.get("usage")  # 有些服务在最后的流事件才给出用量。
                            if isinstance(counters, dict):  # 忽略非字典的异常协议字段。
                                for source, target in (("prompt_tokens", "input_tokens"), ("completion_tokens", "output_tokens")):  # 将兼容协议映射为稳定诊断字段。
                                    value = counters.get(source)  # 单独验证每一个用量值。
                                    if type(value) is int and value >= 0:  # 拒绝布尔值及负数。
                                        usage_totals[target] = max(usage_totals[target], value)  # 相同累计事件不重复计数。
                                        usage[target] = usage_totals[target]  # 失败时也能保存已收到的用量。
                        if not payload.get("choices") and usage is not None and isinstance(payload.get("usage"), dict):  # 兼容只包含总用量的终止事件。
                            continue  # 保留前一条 stop 的完成状态。
                        choice = payload["choices"][0]  # 单轮只消费第一条候选回答。
                        reason = choice.get("finish_reason")  # 读取服务端实际的终止原因。
                        if reason is not None:  # 模型可以拒绝、截断或正常结束。
                            if reason != "stop":  # 不把内容过滤或长度截断当成功。
                                raise ChatFailure("模型拒绝或回答未完成")  # 不传递第三方原始拒绝内容。
                            finished = True  # 后续允许收到可选的 DONE 标记。
                        if choice.get("message", {}).get("refusal") or choice.get("delta", {}).get("refusal"):  # 完整消息和增量中都可能标记拒绝。
                            raise ChatFailure("模型拒绝回答")  # 不把拒绝正文当业务解释。
                        if choice.get("delta", {}).get("tool_calls"):  # 即使第三方响应擅自提出工具调用也不执行。
                            raise ChatFailure("模型响应包含不允许的工具调用")  # 此适配器只接受文本解释。
                        delta = choice.get("delta") or {}  # 增量可能仅带元数据。
                        content = delta.get("content")  # 只读取文本内容，不解析工具调用。
                        if content is not None:  # 非文本内容属于不支持的响应协议。
                            if not isinstance(content, str):  # 防止异常 JSON 类型进入 SSE。
                                raise ChatFailure("模型响应格式不受支持")  # 不猜测非文本输出。
                            if content:  # 不向页面发送空片段。
                                yield content  # 保留真正由模型产生的文本顺序。
                    if not finished:  # TCP 正常关闭却没有 stop 也属于断流。
                        raise ChatFailure("模型流提前中断")  # 不发送完成事件。
        except ChatFailure:  # 可信错误说明已脱敏，无需重新包装。
            raise  # 交由 SSE 工作流返回错误事件。
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):  # 遮蔽网络、超时与协议细节。
            raise ChatFailure("火山引擎通用模型请求失败或超时") from None  # 不暴露第三方响应或请求密钥。
