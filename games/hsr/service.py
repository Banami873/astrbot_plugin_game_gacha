"""星铁抽卡的编排：定池、算一批、一个事务里入账、拼文案与出图。

与 `games/ark/service.py` 同一个位置：`runtime.py` 管装载与协议，本模块管「这一抽按哪些
规则算」。顺序由 `app/pull.py` 排，本模块提供四件事——`prepare`（定池）、`before_draw`
（星铁没有抽前门槛）、`draw`（算与入账）、`reply`（文案与出图）。

**交易与渲染的分界在 `draw` 与 `reply` 之间**：前者提交事务，后者才出图。图画不出来只
少一张图，抽数与水位不回滚。

几条规则在这里，不在 `runtime.py`：

- **抽卡前先看余额**：余额不够连随机数都不摇，结果一条都不产生；真正的防线仍是
  `commit_pulls` 事务里的 `tickets >= cost`——两次读之间余额可能被别的进程改掉。
- **星缘相邀只改角色池歪掉的那 7 位候选**，群星池的可抽名单不受影响，所以按池型分流。
- **水位按池型分桶**，历史池按 `history:<池 id>` 每期独立，不继承现行池。

公开：pull。不做什么：不 import 另一个游戏的包，不重写 `core/` 的通用数学，不装载数据。
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass
from typing import AsyncIterator, Sequence

from astrbot.api import logger

from ...app import pull as pull_flow
from ...core import batch as batch_module
from ...core import economy
from ...core import history_view
from ...core import pity as pity_module
from ...core import sandbox
from ...core import saves
from ...core import settings as settings_module
from . import engine
from . import history as history_module
from . import pools as pool_module
from . import views

# 与 `main.PLUGIN_NAME` 同值。模块不反向 import main——那会成环。
_LOG = "[astrbot_plugin_game_gacha]"

HISTORY_WORD = history_view.HISTORY_WORD

# `历史 <全称> [YYYY-MM-DD]` 的档期。
_DATE_RE = re.compile(r"^20\d{2}-\d{2}-\d{2}$")


async def pull(rt, event, times: int, args=None) -> AsyncIterator:
    """抽 `times` 次。顺序由 `app/pull.py` 排，这里提供星铁的规则与文案。

    Args:
        rt: 星铁运行时，取 `store` / `roster` / `rules` 与时钟。
        event: AstrBot 消息事件。
        times: 这次抽几抽（单抽 1、十连 10）。
        args: 剥掉游戏词之后的词列表。

    Yields:
        要发出去的内容。
    """
    async for chunk in pull_flow.run(_Pull(rt, event, times, args), event):
        yield chunk


class _Pull:
    """星铁在一次抽卡里要提供的四件事：定池、抽与入账、文案与出图。

    星铁没有「先自选才能抽」的门槛，`before_draw` 恒返回 None。
    """

    def __init__(self, rt, event, times: int, args):
        self.rt = rt
        self.shell = rt.shell
        self.store = rt.store
        self.game_id = rt.game_id
        self.newbie_bonus = getattr(rt, "newbie_bonus", 0)
        self.times = times
        self.args = args
        self.settings = None
        self._sandbox_rt = None

    def prepare(self, event) -> pull_flow.Prepared:
        """定池：拆次数、认历史跃迁或现行跃迁、给出这次抽几批。

        Args:
            event: AstrBot 消息事件。

        Returns:
            `app.pull.Prepared`；定不到池时 `problem` 非空。
        """
        rt = self.rt
        if not rt.ready:
            return pull_flow.Prepared(problem=views.render_not_ready(rt.error))

        notice = rt.register(event)
        now = rt.clock()
        words = (
            [str(word) for word in self.args]
            if self.args is not None
            else _query_of(event).split()
        )
        uid, platform = rt.shell._identity(event)
        settings = settings_module.Settings.of(rt.shell)
        verb = "单抽" if self.times == 1 else "十连"
        split = batch_module.split_count(
            words,
            enabled=settings.multi_enabled,
            max_count=settings.multi_max,
            base=self.times,
            verb=verb,
            game_word=rt.prefix,
        )
        if split.error:
            return pull_flow.Prepared(problem=split.error + notice)

        def resolve(candidate: Sequence[str]):
            """词 → `(entry, pool, problem)`。历史池与现行池共用这一条路。"""
            if candidate and str(candidate[0]) == HISTORY_WORD:
                # `历史` 必须紧跟在游戏词之后：写在别处仍然只是个普通词。
                if not settings.history_enabled:
                    return None, None, history_view.render_disabled()
                index = history_module.build(rt.pools, now, settings)
                found, problem = _history_target(
                    index, candidate[1:], rt.prefix, single=self.times == 1
                )
                return found, (found.pool if found else None), problem
            choice = pool_module.choose_pool(rt.pools, now, " ".join(candidate))
            if choice.ok:
                return None, choice.pool, ""
            return None, None, views.render_choice_problem(choice, now)

        entry, pool, problem = resolve(split.words)
        count = split.count
        range_error = split.range_error
        if pool is None and split.token:
            # 「抽历史池的写法」第 4 步：被吃掉的数字可能是跃迁名的一部分。
            retry_entry, retry_pool, _ = resolve(list(split.words) + [split.token])
            if retry_pool is not None:
                entry, pool, count, problem = retry_entry, retry_pool, 1, ""
                # 数字是池名的一部分，不是次数——越界提示必须一起撤销。
                range_error = ""
        if pool is None:
            return pull_flow.Prepared(problem=(range_error or problem) + notice)
        if range_error:
            # 池子认出来了、数字确实只能是次数，才报越界。
            return pull_flow.Prepared(problem=range_error + notice)

        self.settings = settings
        return pull_flow.Prepared(
            uid=uid,
            platform=platform,
            settings=settings,
            now=now,
            notice=notice,
            verb=verb,
            times=self.times,
            count=count,
            pool=pool,
            entry=entry,
        )

    def before_draw(self, prepared, plan) -> str | None:
        """星铁没有抽前门槛，恒返回 None。"""
        return None

    def _pull_rt(self, prepared, plan):
        """沙盒里返回一份空库的 runtime，抽卡走完整事务：水位与仓库写临时档，主档不动。"""
        if not plan.sandbox:
            return self.rt
        if self._sandbox_rt is None:
            self._sandbox_rt = sandbox.rt_for(
                self.rt,
                (prepared.uid, prepared.platform),
                factory=sandbox.fresh_factory(type(self.rt.store)),
            )
        return self._sandbox_rt

    def draw(self, prepared, plan):
        """锁内：算一批、在一个事务里入账。第几批由 `run_batches()` 数。

        Args:
            prepared: 定池结果。
            plan: 落库方案。

        Returns:
            `batch.Run`，每批一条 `_Batch`。抽数不足或未能提交时该批 `error` 非空。
        """
        rt = self.rt
        pull_rt = self._pull_rt(prepared, plan)
        # 水位按桶键取：现行池是池型（角色、光锥、联动角色、联动光锥、常驻各算各的），
        # 历史池是 `history:<池id>`——每期独立，不继承现行池。
        group_key = (
            pity_module.history_group_key(prepared.pool.pool_id)
            if prepared.history
            else prepared.pool.kind
        )

        def draw_one():
            # 扣款认 `ticket_uid`：隔离档 + 共用抽数时，结果进历史档、账从主档走。
            """抽一批并落库。

            Returns:
                `_Batch`；余额不足时只带错误文案，不扣抽数。
            """
            row = pull_rt.store.get_user(plan.ticket_uid, prepared.platform)
            tickets = int(row["tickets"]) if row else 0
            if plan.deducts and tickets < prepared.times:
                return _Batch(error=views.render_insufficient(tickets, prepared.times))
            pity = pull_rt.store.read_pity(
                plan.store_uid, prepared.platform, group_key
            )
            # 星缘相邀只改角色活动/联动池「歪了」的那 7 位候选；群星池的可抽名单不受
            # 影响，所以这里按池型分流。名单跟着存档走，不跟着付款账户走。
            rules = rt.rules
            if prepared.pool.kind in pool_module.CHARACTER_KINDS:
                invited = pull_rt.store.star_invite(plan.store_uid, prepared.platform)
                if invited:
                    rules = rules.with_invite(invited)
            drawn, after_state = engine.draw_batch(
                prepared.times,
                state=pity,
                pool=prepared.pool,
                roster=rt.roster,
                rules=rules,
                rng=random.Random(),
            )
            # 副产物按「这批之前仓库里各有多少件」分档，重复角色第 2~7 次才给星魂。
            # 用户锁保证读仓库与提交之间没人改这个号。
            cone_ids = {cone.item_id for cone in rt.roster.light_cones}
            reward = engine.byproducts(
                drawn,
                pull_rt.store.inventory_of(plan.store_uid, prepared.platform),
                cone_ids,
            )
            commit = pull_rt.store.commit_pulls(
                plan.store_uid,
                prepared.platform,
                group_key=group_key,
                cost=prepared.times,
                pity=after_state,
                item_ids=[item.item_id for item in drawn],
                when=economy.now_iso(),
                standard_add=(
                    prepared.times
                    if prepared.pool.kind == pool_module.KIND_STANDARD
                    else 0
                ),
                stardust=reward.stardust,
                embers=reward.embers,
                free=plan.free,
                ticket_uid=plan.ticket_uid,
            )
            if not commit.committed:
                # 上面刚看过余额还是扣不动：只可能是并发改了这个号。照实说余额。
                return _Batch(
                    error=views.render_insufficient(commit.tickets, prepared.times)
                )
            return _Batch(pulled=drawn, after=after_state, tickets=commit.tickets)

        return batch_module.run_batches(prepared.count, draw_one)

    async def reply(self, prepared, plan, result, auto_exited: bool) -> pull_flow.Reply:
        """入账之后：拼文案、出图。

        出图或简报抛异常只让图消失，退回完整文字；抽数与水位已经在事务里提交，不回滚。

        Args:
            prepared: 定池结果。
            plan: 落库方案。
            result: `draw()` 返回的 `batch.Run`。
            auto_exited: 隐性沙盒是否在这次抽卡中自动退出。

        Returns:
            `app.pull.Reply`，含文字与可选图片路径。
        """
        rt = self.rt
        outcomes = result.outcomes
        pulled = [item for batch in outcomes for item in batch.pulled]
        after = outcomes[-1].after
        tickets_after = outcomes[-1].tickets

        head = history_view.render_sandbox_head() + "\n" if plan.no_write else ""
        tail = "\n" + saves.sandbox_auto_exit_note(auto_exited) if auto_exited else ""
        notice = prepared.notice
        # 渲染胶水在 `runtime.py` 里按「装不装得上 PIL」决定有没有，这里问一次。
        render_glue = render_glue_module()

        if prepared.count > 1:
            # 一次多抽：一条摘要，不逐条列 30 抽。
            params = rt.rules.params(prepared.pool.kind)
            fives = [item for item in pulled if item.star == 5]
            extra = []
            if prepared.pool.kind != pool_module.KIND_STANDARD and fives:
                up = [item.name for item in fives if item.is_up]
                extra.append(
                    "本期 UP：" + "、".join(up) if up else "下次 5★ 必出本期 UP"
                )
            summary = batch_module.render_summary(
                head=batch_module.title(
                    prepared.verb,
                    prepared.count,
                    history=prepared.history,
                    sandbox=plan.no_write,
                ),
                total=prepared.total,
                tickets=tickets_after,
                items=[(item.star, item.name) for item in pulled],
                top_star=5,
                water_line=f"水位 5★ {after.five_counter}/{params.hard5}",
                extra=extra,
                secondary_limit=self.settings.multi_summary_limit,
            ) + tail + notice
            if not self.settings.multi_text:
                paths = []
                if render_glue is not None:
                    try:
                        for batch in outcomes:
                            paths.append(
                                await render_glue.render_result_image(
                                    rt, prepared.pool, batch.pulled
                                )
                            )
                    except Exception as exc:  # noqa: BLE001 —— 出图坏了不许影响已入账
                        logger.warning(f"{_LOG} 星铁多抽出图失败，降级为文字：{exc}")
                        paths = []
                if paths and all(path is not None for path in paths):
                    return pull_flow.Reply(
                        summary, tuple(str(path) for path in paths)
                    )
            return pull_flow.Reply(summary)

        # 事务已提交：出图只影响发什么，不影响抽数与水位。出图或简报有任何
        # 异常都退回原来的完整文字，玩家不会白抽一次，也不会收到半张图。
        image_path = None
        if render_glue is not None:
            try:
                image_path = await render_glue.render_result_image(
                    rt, prepared.pool, pulled
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"{_LOG} 星铁出图失败，降级为文字：{exc}")
                image_path = None
        brief = ""
        if image_path is not None:
            try:
                brief = (
                    head
                    + views.render_pull_brief(
                        pulled,
                        tickets=tickets_after,
                        pity=after,
                        rules=rt.rules,
                        pool_kind=prepared.pool.kind,
                    )
                    + tail
                    + notice
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"{_LOG} 星铁水位简报失败，降级为文字：{exc}")
                image_path = None
        if image_path is not None:
            return pull_flow.Reply(brief, (str(image_path),))

        return pull_flow.Reply(
            head
            + views.render_pulls(
                prepared.pool,
                pulled,
                cost=prepared.times,
                tickets=tickets_after,
                pity=after,
                rules=rt.rules,
            )
            + tail
            + notice
        )


def render_glue_module():
    """取渲染胶水模块，缺 PIL 时返回 None。

    惰性取是为了不让本模块在导入时就拖着 PIL：`runtime.py` 已经按环境判断过一次，
    这里只是问它要结果。

    Returns:
        渲染胶水模块，或 None（出图不可用）。
    """
    from . import runtime as runtime_module

    return runtime_module.render_glue


@dataclass(frozen=True)
class _Batch:
    """一批抽卡的结果。`error` 非空时其余字段没有意义（这批没成）。

    Args:
        pulled: 这一批抽到的结果。
        after: 抽完之后的水位。
        tickets: 扣款后的余额。
        error: 失败文案。
    """

    pulled: tuple = ()
    after: object = None
    tickets: int = 0
    error: str = ""


def _history_target(index, rest: Sequence[str], game_word: str, *, single: bool):
    """把 `历史 <跃迁全称> [档期]` 解析成 `(entry, problem)`。

    星铁有多组同名多期，所以全称按「去掉末尾档期之后的全部词」拼回去做全等比对，绝不做前缀
    匹配——前缀一次能命中十几期。
    """
    parts = [str(word).strip() for word in rest if str(word).strip()]
    date = ""
    if parts and _DATE_RE.match(parts[-1]):
        date = parts.pop()
    name = " ".join(parts).strip()
    verb = "单抽" if single else "十连"
    if not name:
        return None, (
            f"用法：/{verb} {game_word} 历史 <跃迁全称> [YYYY-MM-DD]\n"
            f"看有哪些：/历史卡池 {game_word}"
        )
    if "@" in name:
        head, _, tail = name.partition("@")
        if _DATE_RE.match(tail.strip()):
            name, date = head.strip(), tail.strip()
    match = history_module.resolve(index, name, date)
    if match.ok:
        return match.entry, ""
    return None, history_view.render_match_problem(
        match,
        name,
        game_word=game_word,
        scope_words="首次角色 / 首次光锥",
        verb=verb,
        year=index.latest_year(),
    )


def _query_of(event) -> str:
    """取指令名之后的部分当池名。`/十连 星铁 愚戏众星` 取到 `愚戏众星`。"""
    text = (getattr(event, "message_str", "") or "").strip()
    parts = text.split()
    return " ".join(parts[1:]) if len(parts) > 1 else ""
