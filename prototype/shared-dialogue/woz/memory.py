"""One real conversation store shared by every body."""
from dataclasses import dataclass, asdict
import uuid


@dataclass
class Turn:
    id: str
    role: str
    text: str
    body: str
    source: str
    delivery: str = "received"
    deleted: bool = False
    context_valid: bool = True


class MemoryStore:
    def __init__(self):
        self.session_id = uuid.uuid4().hex
        self.revision = 0
        self.turns = []

    def add(self, role, text, body, source, delivery="received"):
        text = self.validate(text)
        turn = Turn(uuid.uuid4().hex, role, text, body, source, delivery)
        self.turns.append(turn)
        self.revision += 1
        return turn

    @staticmethod
    def validate(text):
        if not isinstance(text, str) or not text.strip() or len(text) > 2000:
            raise ValueError("文字须为 1–2000 个字符")
        return text.strip()

    def get(self, turn_id):
        turn = next((t for t in self.turns if t.id == turn_id), None)
        if turn is None:
            raise ValueError("未找到这条记录")
        return turn

    def edit(self, turn_id, text=None):
        turn = self.get(turn_id)
        if turn.role != "user":
            raise ValueError("只能更正或删除用户输入")
        if text is None:
            turn.deleted, turn.text = True, ""
        else:
            turn.text, turn.deleted = self.validate(text), False
        # An answer based on the old input must not reintroduce corrected facts.
        index = self.turns.index(turn)
        for following in self.turns[index + 1:]:
            if following.role == "assistant":
                following.context_valid = False
        self.revision += 1

    @staticmethod
    def system_prompt(body, handoff=False, tone="", *, intent="", notes=""):
        prompt = (
            "你是同一个陪伴 Agent，通过 Reachy Mini 或 Go2 与用户交流。"
            "不限定语言，自然跟随用户当前使用的语言交流（除非用户要求切换语言），回复保持口语化、简短，通常一至两句。"
            "只依据本段记录，不虚构过去的记忆，不声称自己已做出身体动作。"
            "尊重用户暂停和结束的要求。当前身体：" + body +
            ("。这是换身体后的接续，请自然承接已有话题，不重问已回答的信息。" if handoff else "")
        )
        # Rehearsal context from the workshop group's design: keeps the conversation grounded
        # in the designed scenario without scripting lines or narrating robot actions.
        rehearsal = []
        if intent:
            rehearsal.append("当前排练的触发时刻与表达意图：" + intent)
        if notes:
            rehearsal.append("当前身体的空间、接触与场景设定：" + notes)
        if tone:
            rehearsal.append("工作坊小组为这个身体设计的语气与情感表达：" + tone)
        if rehearsal:
            style = "并按设计的语气调整措辞、语气和节奏；" if tone else ""
            rehearsal.append(
                "请将以上内容作为当前对话的情景背景，让交流自然聚焦在这个情景中，" + style +
                "台词仍根据当前对话生成，不要直接复述或点破这段设计说明，也不要口头播报动作或声称已做出身体动作。"
            )
            prompt += "\n" + "\n".join(rehearsal)
        return prompt

    def context(self, body, handoff=False, tone="", *, intent="", notes=""):
        messages = [{"role": "system", "content": self.system_prompt(body, handoff, tone, intent=intent, notes=notes)}]
        for turn in self.turns:
            if turn.deleted or not turn.context_valid:
                continue
            if turn.role == "assistant":
                if turn.delivery in {"pending", "ready", "cancelled", "failed"}:
                    continue
                text = turn.text
                if turn.delivery not in {"preview_completed", "operator_confirmed"}:
                    text += "（这条回复未确认完整播放，用户可能只听到一部分。）"
            else:
                text = turn.text
            messages.append({"role": turn.role, "content": text})
        if len(messages) == 1:
            raise ValueError("先输入一条用户信息，再开始接续")
        if sum(len(m["content"]) for m in messages) > 24000:
            raise ValueError("当前对话已达到本版上下文上限，请结束后建立新场次")
        return messages

    def snapshot(self):
        return [asdict(t) for t in self.turns]
