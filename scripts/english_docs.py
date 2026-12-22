"""English publication copy for the personal site. Keep upstream sources intact."""
import re

# Only the introductory prose in these two executed notebooks needs translation.
# Match individual source lines so a changed notebook cannot silently reuse old rules.
STRATEGY_LINES = {
    "这篇只做一件事：用 DeTime 分解出来的 `trend` 直接产生交易信号。":
        "This example uses the `trend` component from DeTime to generate trading signals.",
    "这篇只做震荡恢复。假设最近窗口里趋势不强，价格主要围绕 `trend + cycle` 波动。":
        "This example models mean reversion in a range-bound market. It assumes a weak trend "
        "over the recent window, with prices fluctuating around the level implied by `trend + cycle`.",
    "策略逻辑：": "**Strategy rules**",
    "1. `trend_slope > 0` 且 `trend_strength` 足够强，说明进入上涨趋势状态。":
        "1. Identify an uptrend when `trend_slope > 0` and `trend_strength` exceeds the threshold.",
    "2. `cycle_position` 不在过热区，避免在周期顶部追进去。":
        "2. Skip entries when `cycle_position` is near the top of the cycle.",
    "3. `residual_abs_z` 不过大，避免追到结构外的异常拉伸。":
        "3. Skip entries with a large `residual_abs_z`, which signals an unusual departure from the fitted structure.",
    "4. 如果有成交量分解，则用 `volume_trend_slope / volume_residual_z` 确认参与度。":
        "4. When a volume decomposition is available, use `volume_trend_slope` and `volume_residual_z` "
        "to confirm market participation.",
    "1. 先用 `abs(trend_strength)` 判断是否是弱趋势/震荡环境。":
        "1. Use `abs(trend_strength)` to check whether the market is weakly trending or range-bound.",
    "2. `fair value = exp(trend + cycle)`。": "2. Estimate fair value as `exp(trend + cycle)`.",
    "3. `residual_z < -entry_z`：价格低于当前趋势+周期结构，做多或买入。":
        "3. When `residual_z < -entry_z`, the price is below fair value. The strategy buys or opens a long position.",
    "4. `residual_z > entry_z`：价格高于当前趋势+周期结构，卖出或做空。":
        "4. When `residual_z > entry_z`, the price is above fair value. The strategy sells or opens a short position.",
    "5. 回到 `residual_z ≈ 0` 附近退出。": "5. Exit when `residual_z` returns to approximately zero.",
    "信号在第 t 根 bar 结束后生成，回测用下一根 bar 的开盘价成交。":
        "Generate the signal at the close of bar `t`. The backtest fills the order at the next bar’s opening price.",
}

# The Linux/macOS section appears only in the translated installation guide.
MANUAL_SETUP = """## Manual MCP setup on Linux and macOS

For Cursor, Codex IDE or a standalone MCP client, create a local Python environment
with [uv](https://docs.astral.sh/uv/getting-started/installation/). The first run
may need a network connection to download Python and dependencies. If you have
the native Codex plugin ZIP, skip this step and use [the ZIP installer](#codex).
For Windows PowerShell, see [Assistant setup](assistant_setup.md).

```bash
git clone https://github.com/ZipengWu365/TOMC.git
cd TOMC
uv venv --python 3.12 --seed .venv
source .venv/bin/activate
python -m pip install -e '.[mcp]'
```

With system Python, use `python3 -m venv .venv` to create the environment.
On Ubuntu and Debian, the default interpreter may need `sudo apt install python3-venv`.
If a missing `ensurepip` left a partial environment, finish setting it up with these commands.

```bash
uv venv --python 3.12 --allow-existing --seed .venv
source .venv/bin/activate
python -m pip install -e '.[mcp]'
```

For the local demo, install `python -m pip install -e '.[demo,mcp]'`, run
`python -m demo.app` and open `http://127.0.0.1:7860`. The [Linux check](linux_validation.md)
used Ubuntu 24.04.5, Python 3.12.13 and Gradio 5.49.1. That check did not cover macOS.

"""


def english_markdown(project, path, text):
    if project == "detime":
        if path.name in {"01_detime_trend_following_strategy_lab.md",
                         "02_detime_oscillation_reversion_strategy_lab.md"}:
            intro, marker, cells = text.partition('<div class="notebook-cell">')
            for original, translation in STRATEGY_LINES.items():
                intro = intro.replace(original, translation)
            return intro + marker + cells
        return text

    # Remove language selectors and their adjacent separators, retaining sibling links.
    text = text.replace("[Request policy / 中文](context_ownership_zh.md)", "[Request policy](context_ownership.md)")
    text = re.sub(r"\*\*English\*\* \| \[简体中文\]\([^)]+\)(?: · )?", "", text)
    selector = r"\[(?:中文[^\]]*|Chinese guide)\]\((?:[^)\n]*_zh\.md|#chinese-quickstart)\)"
    text = re.sub(r" · " + selector + "|" + selector + r"(?: · )?", "", text)
    # These summaries repeat the preceding English instructions and dated results.
    if path.name in {"desktop_companion.md", "macos_usage.md", "traffic_metrics.md"}:
        text = re.sub(r"^## (?:Chinese quickstart|中文说明)\n.*?(?=^## |\Z)", "", text, flags=re.M | re.S)
    if path.name in {"macos_usage.md", "validation.md"}:
        text = re.sub(r"^中文：.*?\n\n", "", text, flags=re.M | re.S)
    if path.name == "assistant_plugin.md" and "## Manual MCP setup on Linux and macOS" not in text:
        text = text.replace("## Claude Desktop\n", MANUAL_SETUP + "## Claude Desktop\n", 1)
    if path.name == "deepseek_harness_validation_20261029.md":
        # The original screenshots are evidence. Present the exchange in English
        # and leave the original captures available at their existing locations.
        for stage, summary in {
            "save": "**Save.** The first session wrote one entry to `dsh-live-20261029-cedar`.",
            "recall": "**Recall.** The second session recovered all four fields. The note did not specify "
                      "which service used the port or which retry cases remained open.",
            "checklist": "**Follow-up.** The model suggested verifying the service on port 4826, "
                         "checking the public API for changes and completing the retry tests. "
                         "It left the verification marker out of the three action items.",
        }.items():
            capture = f"assets/deepseek-harness/20261029-{stage}.png"
            text = re.sub(r"!\[[^\]]*\]\(" + re.escape(capture) + r"\)",
                          f"{summary} [Original {stage} screenshot]({capture})", text)
    if path.name == "platform_checks.md":
        text = text.replace("These Linux checks made no model calls.",
                            "The test used Ubuntu 24.04.5, Codex CLI 0.159.0-alpha.12.1, temporary settings "
                            "and a separate memory store. It covered the Claude `.mcpb` backend. "
                            "It did not include GUI installation or model calls.")
    if path.name == "paper_scope.md":
        text = re.sub(r"^\*\*TOMC 的核心.*$", "The compiler itself is stateless. A local notebook can supply "
                      "history, and the MCP plugin provides access to the compiler.", text, flags=re.M)
    if path.name == "macos_usage.md":
        text = text.replace("For the tested Chinese task, enter `当前 framework 和 backup_framework 的值是什么？`",
                            "For the English equivalent of the tested prompt, enter "
                            "`What are the current values of framework and backup_framework?`")
    if path.name == "release_notes_0.3.0.md":
        text = text.replace("Chinese state words such as 现在、目前、改成 are recognised",
                            'the parser recognises Chinese expressions meaning “now”, “currently” and “change to”')
    return (text.replace(' (or **试一下 TOMC Memory**)', '').replace(' (or "试一下 TOMC Memory")', '')
            .replace("演示数据 · DEMO DATA", "DEMO DATA")
            .replace("**插件 → MCP 服务器 → 配置 MCP** (Plugins → MCP servers → Configure MCP)",
                     "**Plugins → MCP servers → Configure MCP**"))
