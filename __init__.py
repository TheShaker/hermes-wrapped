"""hermes-wrapped-recap as a Hermes plugin: `hermes wrapped-deck` in a terminal, /wrapped-deck in any chat.

Same engine as the standalone script (wrapped_core/). Local only: reads state.db files read-only, runs git log,
and (terminal command only) a local headless browser for PNGs. No network, no model calls.
"""
import argparse
import logging
import re
from pathlib import Path

from .wrapped_core import engine

logger = logging.getLogger(__name__)
_ctx = None


def _cfg(key, default=None):
    try:
        v = _ctx.get_config(key) if _ctx is not None else None
    except Exception:
        v = None
    return default if v in (None, "") else v


def _apply_config(a):
    a.show_names = a.show_names or bool(_cfg("show_names", False))
    a.redact = list(a.redact or []) + list(_cfg("redact", []) or [])
    a.git_root = list(a.git_root or []) + list(_cfg("git_roots", []) or [])
    a.exclude_repo = list(a.exclude_repo or []) + list(_cfg("exclude_repos", []) or [])
    a.name = a.name or _cfg("name", "")
    a.tz = a.tz or _cfg("timezone", "")
    a.browser = a.browser or _cfg("browser_path", None)
    return a


def _cli_setup(parser):
    engine.add_args(parser)


def _cli_handler(args):
    try:
        print(engine.report(engine.run(_apply_config(args))))
        return 0
    except SystemExit as exc:
        print(f"hermes-wrapped-recap: {exc.code}")
        return 1
    except Exception as exc:
        logger.warning("hermes-wrapped-recap failed: %s", exc)
        print(f"hermes-wrapped-recap: could not build your wrapped ({type(exc).__name__}: {exc})")
        return 1


USAGE = ("/wrapped-deck            all time: story deck + calendar page (HTML)\n"
         "/wrapped-deck 2026       a calendar year\n"
         "/wrapped-deck month      last 31 days (also: week)\n"
         "/wrapped-deck names      show real profile/repo names\n"
         "/hermes-wrapped-recap:wrapped  same, but the agent attaches the files to the chat\n"
         "PNG cards: run 'hermes wrapped-deck' in a terminal.")

ATTACH_HINT = ("\nFiles are on the machine Hermes runs on. To get them attached here, "
               "use /hermes-wrapped-recap:wrapped (same arguments).")


def slash_wrapped(raw_args="", **_kw):
    try:
        toks = (raw_args or "").lower().split()
        if any(t in ("help", "-h", "--help", "?") for t in toks):
            return USAGE
        argv = ["--no-png"]
        for t in toks:
            if re.fullmatch(r"(19|20)\d\d", t):
                argv += ["--period", "year", "--year", t]
            elif t in ("week", "month", "all"):
                argv += ["--period", t]
            elif t in ("names", "show-names"):
                argv.append("--show-names")
        a = _apply_config(engine.add_args(argparse.ArgumentParser()).parse_args(argv))
        return engine.report(engine.run(a)) + "\nOpen the story HTML in a browser and tap through." + ATTACH_HINT
    except SystemExit as exc:
        return f"hermes-wrapped-recap: {exc.code}"
    except Exception as exc:  # never break the chat
        logger.warning("hermes-wrapped-recap: /wrapped-deck failed: %s", exc)
        return f"hermes-wrapped-recap: could not read the history ({type(exc).__name__})."


def register(ctx):
    global _ctx
    _ctx = ctx
    ctx.register_command("wrapped-deck", slash_wrapped,
                         description="Your agent fleet as a tap-through story deck and a calendar page",
                         args_hint="[2026|month|week|all|names]")
    ctx.register_cli_command("wrapped-deck", "Your agent fleet as a story deck and calendar (HTML + PNG)",
                             _cli_setup, _cli_handler,
                             description="Reads every state.db (default + profiles) read-only, plus git log, and writes "
                                         "a 9:16 story deck and a calendar page. PNGs via a local headless browser.")
    # /hermes-wrapped-recap:wrapped: an agent turn that runs the CLI and attaches the files (a slash reply is text only).
    # Older Hermes without register_skill keeps the two commands above.
    if hasattr(ctx, "register_skill"):
        try:
            ctx.register_skill("wrapped", Path(__file__).parent / "skills" / "wrapped" / "SKILL.md",
                               description="Build your Hermes Wrapped deck and attach the files to the chat")
        except Exception as exc:
            logger.warning("hermes-wrapped-recap: could not register the wrapped skill: %s", exc)
