"""The ``calc`` tool: deterministic arithmetic, so the LLM never has to do sums itself."""

from __future__ import annotations

import ast
import math
import operator
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, Field

from tools.errors import InvalidRequestError
from tools.evidence import evidence_id

MAX_EXPRESSION_CHARS = 200
MAX_NODES = 100
MAX_EXPONENT = 64

BINARY_OPERATORS: dict[type[ast.operator], Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
UNARY_OPERATORS: dict[type[ast.unaryop], Callable[[Any], Any]] = {ast.UAdd: operator.pos, ast.USub: operator.neg}


class CalcRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expression: str = Field(max_length=MAX_EXPRESSION_CHARS)


class CalcResult(BaseModel):
    evidence_id: str
    expression: str
    value: float


def _evaluate(node: ast.AST) -> float:
    """Evaluate only numbers and arithmetic. Names, attributes and calls fall through and are refused."""
    if isinstance(node, ast.Expression):
        return _evaluate(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.UnaryOp) and type(node.op) in UNARY_OPERATORS:
        return UNARY_OPERATORS[type(node.op)](_evaluate(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in BINARY_OPERATORS:
        left, right = _evaluate(node.left), _evaluate(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > MAX_EXPONENT:
            raise InvalidRequestError(f"Exponents above {MAX_EXPONENT} are not allowed.")
        return BINARY_OPERATORS[type(node.op)](left, right)
    raise InvalidRequestError("Only numbers and + - * / % ** with brackets are allowed.")


def calc(request: CalcRequest) -> CalcResult:
    """Evaluate an arithmetic expression without using ``eval``."""
    try:
        tree = ast.parse(request.expression, mode="eval")
    except (SyntaxError, ValueError, RecursionError) as error:
        raise InvalidRequestError("The expression could not be parsed.") from error
    if sum(1 for _ in ast.walk(tree)) > MAX_NODES:
        raise InvalidRequestError("The expression is too long.")
    try:
        value = _evaluate(tree)
        result = float(value)
    except ZeroDivisionError as error:
        raise InvalidRequestError("Division by zero.") from error
    except (OverflowError, TypeError) as error:
        raise InvalidRequestError("The result is out of range.") from error
    if not math.isfinite(result):
        raise InvalidRequestError("The result is out of range.")
    return CalcResult(
        evidence_id=evidence_id("calc", request.model_dump()),
        expression=request.expression,
        value=result,
    )
