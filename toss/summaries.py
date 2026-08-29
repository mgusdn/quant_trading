"""유튜브 영상 요약본(summaries/*.md) frontmatter 파서.

일반 YAML 파서가 아니라 docs/youtube-backtest-spec.md §2 스키마 전용 파서다.
외부 라이브러리(PyYAML 등) 없이 순수 파이썬으로 들여쓰기 기반 서브셋만 해석한다.

필수 키가 빠졌거나 형식이 잘못된 파일/항목은 건너뛰고 stderr에 WARN을 출력한다.
전체 실행은 절대 중단하지 않는다 (스펙 §2 파서 규칙).
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REQUIRED_TOP_KEYS = ("video_id", "url", "channel", "title", "published_at")
REQUIRED_MENTION_KEYS = ("symbol", "name", "market", "stance", "conviction", "quote")
REQUIRED_RULE_KEYS = ("id", "description", "kind")
VALID_MARKETS = {"KR", "US"}
VALID_STANCES = {"BULLISH", "BEARISH", "NEUTRAL", "MENTION_ONLY"}
VALID_CONVICTIONS = {"HIGH", "MID", "LOW"}

# 픽 집계에서 매수 후보로 취급하는 stance (스펙 §2 파서 규칙:
# MENTION_ONLY/NEUTRAL은 픽에서 제외, BEARISH는 회피 픽으로 별도 집계)
BUY_PICK_STANCES = ("BULLISH",)
AVOID_PICK_STANCES = ("BEARISH",)


class SummaryParseError(ValueError):
    """frontmatter 들여쓰기·구조가 스키마를 벗어났을 때."""


@dataclass
class Mention:
    symbol: str
    name: str
    market: str
    stance: str
    conviction: str
    quote: str
    horizon_months: int | None = None


@dataclass
class Rule:
    id: str
    description: str
    kind: str
    params: dict[str, Any] = field(default_factory=dict)


@dataclass
class Summary:
    path: Path
    video_id: str
    url: str
    channel: str
    title: str
    published_at: str
    summary_written_at: str | None
    mentions: list[Mention]
    rules: list[Rule]


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _strip_quotes(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        return s[1:-1]
    return s


def _parse_scalar(raw: str) -> Any:
    s = raw.strip()
    if s in ("null", "~", ""):
        return None
    if s.lower() in ("true", "false"):
        return s.lower() == "true"
    try:
        return int(s)
    except ValueError:
        pass
    return _strip_quotes(s)


def extract_frontmatter(text: str) -> str | None:
    """파일 맨 앞의 `---` ... `---` 블록 내용을 반환한다. 없으면 None."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return "\n".join(lines[1:i])
    return None


def _parse_block(lines: list[str], indent: int) -> Any:
    """`indent` 칸에 정렬된 연속 줄들을 dict 또는 list로 해석한다.

    지원 형태 (스펙 §2 스키마에 필요한 만큼만):
      key: value
      key:            (다음 줄부터 더 깊은 들여쓰기로 dict/list 값 이어짐)
      key: []
      - key: value    (리스트 항목의 첫 줄. 이후 줄은 항목 본문)
    """
    result: dict[str, Any] | list[Any] | None = None
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        cur = _indent(line)
        if cur < indent:
            break
        if cur > indent:
            raise SummaryParseError(f"예상치 못한 들여쓰기: {line!r}")
        body = line[indent:]

        if body.startswith("- "):
            if result is None:
                result = []
            if not isinstance(result, list):
                raise SummaryParseError(f"리스트와 맵이 섞여 있어요: {line!r}")
            item_indent = indent + 2
            item_lines = [" " * item_indent + body[2:]]
            i += 1
            while i < n and (not lines[i].strip() or _indent(lines[i]) > indent):
                item_lines.append(lines[i])
                i += 1
            result.append(_parse_block(item_lines, item_indent))
            continue

        if result is None:
            result = {}
        if not isinstance(result, dict):
            raise SummaryParseError(f"리스트와 맵이 섞여 있어요: {line!r}")
        if ":" not in body:
            raise SummaryParseError(f"'key: value' 형식이 아니에요: {line!r}")
        key, _, rest = body.partition(":")
        key = key.strip()
        rest = rest.strip()
        i += 1
        if rest == "[]":
            result[key] = []
        elif rest == "{}" or rest == "":
            nested: list[str] = []
            while i < n and (not lines[i].strip() or _indent(lines[i]) > indent):
                nested.append(lines[i])
                i += 1
            result[key] = _parse_block(nested, indent + 2) if nested else ({} if rest == "{}" else None)
        else:
            result[key] = _parse_scalar(rest)
    return result if result is not None else {}


def _warn(path: Path | str, message: str) -> None:
    print(f"WARN: {path} — {message}", file=sys.stderr)


def _build_mention(path: Path | str, index: int, raw: dict[str, Any]) -> Mention | None:
    missing = [k for k in REQUIRED_MENTION_KEYS if not raw.get(k)]
    if missing:
        _warn(path, f"mentions[{index}] 필수 키 누락: {', '.join(missing)}")
        return None
    if raw["market"] not in VALID_MARKETS:
        _warn(path, f"mentions[{index}] market 값이 올바르지 않음: {raw['market']!r}")
        return None
    if raw["stance"] not in VALID_STANCES:
        _warn(path, f"mentions[{index}] stance 값이 올바르지 않음: {raw['stance']!r}")
        return None
    if raw["conviction"] not in VALID_CONVICTIONS:
        _warn(path, f"mentions[{index}] conviction 값이 올바르지 않음: {raw['conviction']!r}")
        return None
    horizon = raw.get("horizon_months")
    return Mention(
        symbol=str(raw["symbol"]), name=str(raw["name"]), market=raw["market"],
        stance=raw["stance"], conviction=raw["conviction"], quote=str(raw["quote"]),
        horizon_months=int(horizon) if isinstance(horizon, int) else None,
    )


def _build_rule(path: Path | str, index: int, raw: dict[str, Any]) -> Rule | None:
    missing = [k for k in REQUIRED_RULE_KEYS if not raw.get(k)]
    if missing:
        _warn(path, f"rules[{index}] 필수 키 누락: {', '.join(missing)}")
        return None
    params = raw.get("params") or {}
    if not isinstance(params, dict):
        _warn(path, f"rules[{index}] params 형식이 올바르지 않음")
        params = {}
    return Rule(id=str(raw["id"]), description=str(raw["description"]),
                kind=str(raw["kind"]), params=params)


def parse_summary_text(text: str, path: Path | str = "<string>") -> Summary | None:
    """요약본 마크다운 전체 텍스트를 파싱한다.

    frontmatter가 없거나, 필수 키가 빠졌거나, 구조가 스키마를 벗어나면
    None을 반환하고 stderr에 WARN을 남긴다 (예외를 던지지 않음).
    """
    fm_text = extract_frontmatter(text)
    if fm_text is None:
        _warn(path, "frontmatter(--- ... ---) 없음")
        return None

    try:
        data = _parse_block(fm_text.splitlines(), 0)
    except SummaryParseError as exc:
        _warn(path, f"파싱 실패: {exc}")
        return None

    if not isinstance(data, dict):
        _warn(path, "frontmatter가 key: value 맵 형태가 아님")
        return None

    missing = [k for k in REQUIRED_TOP_KEYS if not data.get(k)]
    if missing:
        _warn(path, f"필수 키 누락: {', '.join(missing)}")
        return None

    mentions: list[Mention] = []
    for idx, raw in enumerate(data.get("mentions") or []):
        if not isinstance(raw, dict):
            _warn(path, f"mentions[{idx}] 형식이 올바르지 않음")
            continue
        built = _build_mention(path, idx, raw)
        if built is not None:
            mentions.append(built)

    rules: list[Rule] = []
    for idx, raw in enumerate(data.get("rules") or []):
        if not isinstance(raw, dict):
            _warn(path, f"rules[{idx}] 형식이 올바르지 않음")
            continue
        built = _build_rule(path, idx, raw)
        if built is not None:
            rules.append(built)

    written_at = data.get("summary_written_at")
    return Summary(
        path=Path(path),
        video_id=str(data["video_id"]),
        url=str(data["url"]),
        channel=str(data["channel"]),
        title=str(data["title"]),
        published_at=str(data["published_at"]),
        summary_written_at=str(written_at) if written_at else None,
        mentions=mentions,
        rules=rules,
    )


def load_summaries(directory: Path | str = "summaries") -> list[Summary]:
    """`directory` 안의 모든 `*.md` 요약본을 파싱해 반환한다.

    `_`로 시작하는 파일(`_TEMPLATE.md` 등)은 건너뛴다.
    파싱에 실패한 개별 파일은 건너뛰고 WARN만 출력, 전체 실행은 중단하지 않는다.
    파일명 순으로 정렬해 반환한다 (published_at 기준 정렬은 호출자 책임).
    """
    directory = Path(directory)
    if not directory.is_dir():
        return []
    results: list[Summary] = []
    for path in sorted(directory.glob("*.md")):
        if path.name.startswith("_"):
            continue
        text = path.read_text(encoding="utf-8")
        summary = parse_summary_text(text, path=path)
        if summary is not None:
            results.append(summary)
    return results


def actionable_mentions(mentions: list[Mention]) -> list[Mention]:
    """MENTION_ONLY/NEUTRAL을 뺀, 매수(BULLISH) 또는 회피(BEARISH) 픽만 반환한다."""
    wanted = set(BUY_PICK_STANCES) | set(AVOID_PICK_STANCES)
    return [m for m in mentions if m.stance in wanted]
