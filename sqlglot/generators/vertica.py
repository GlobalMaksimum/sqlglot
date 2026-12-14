from __future__ import annotations

from functools import reduce

from sqlglot import exp, generator, transforms
from sqlglot.dialects.dialect import (
    date_delta_sql,
    rename_func,
    strposition_sql,
    timestamptrunc_sql,
    unit_to_str,
    unit_to_var,
)


def _timestampadd_sql(self: VerticaGenerator, expression: exp.DateAdd | exp.DateSub) -> str:
    # DATE_ADD(x, INTERVAL n unit) -> TIMESTAMPADD(unit, n, x); Vertica has no DATE_ADD
    amount = expression.expression
    if amount.is_string and amount.name.lstrip("-").isdigit():
        amount = exp.Literal.number(amount.name)
    if isinstance(expression, exp.DateSub):
        amount = exp.Neg(this=exp.paren(amount, copy=False) if not amount.is_number else amount)
    return self.func("TIMESTAMPADD", unit_to_var(expression), amount, expression.this)


def _listagg_sql(self: VerticaGenerator, expression: exp.GroupConcat) -> str:
    # STRING_AGG / GROUP_CONCAT -> LISTAGG(x USING PARAMETERS separator='...')
    #                              [WITHIN GROUP (ORDER BY ...)]
    this = expression.this
    order = None
    if isinstance(this, exp.Order):
        order = this
        this = this.this

    separator = expression.args.get("separator")
    params = ""
    if separator:
        if not separator.is_string:
            self.unsupported("LISTAGG only accepts a literal string separator in Vertica")
        params = f" USING PARAMETERS separator={self.sql(separator)}"

    sql = f"LISTAGG({self.sql(this)}{params})"
    if order:
        sql = f"{sql} WITHIN GROUP (ORDER BY {self.expressions(order, flat=True)})"
    return sql


def _approx_percentile_sql(self: VerticaGenerator, expression: exp.ApproxQuantile) -> str:
    quantile = expression.args.get("quantile")
    if not (quantile and (quantile.is_number or quantile.is_string)):
        self.unsupported("APPROXIMATE_PERCENTILE only accepts a literal percentile in Vertica")
    percentiles = exp.Literal.string(quantile.name if quantile else "")
    return f"APPROXIMATE_PERCENTILE({self.sql(expression.this)} USING PARAMETERS percentiles={self.sql(percentiles)})"


class VerticaGenerator(generator.Generator):
    # Vertica's CONCAT takes exactly two arguments (see concat_sql)
    SUPPORTS_SINGLE_ARG_CONCAT = False
    # NULLS FIRST/LAST is only accepted inside OVER (...); a plain ORDER BY gets an
    # extra sort key instead (see ordered_sql)
    NULL_ORDERING_SUPPORTED = None
    # No FILTER (WHERE ...) on aggregates
    AGGREGATE_FILTER_SUPPORTED = False
    # No VALUES lists in FROM; they become UNION ALL
    VALUES_AS_TABLE = False

    TYPE_MAPPING = {
        **generator.Generator.TYPE_MAPPING,
        exp.DataType.Type.INTERVAL: "BIGINT",
        # Vertica has no TEXT type. Use the longest regular VARCHAR: a bare VARCHAR
        # defaults to 80 characters in column definitions, and LONG VARCHAR does not
        # support LIKE.
        exp.DataType.Type.TEXT: "VARCHAR(65000)",
        exp.DataType.Type.TINYTEXT: "VARCHAR(255)",
        exp.DataType.Type.MEDIUMTEXT: "LONG VARCHAR",
        exp.DataType.Type.LONGTEXT: "LONG VARCHAR",
        exp.DataType.Type.TINYBLOB: "VARBINARY(255)",
        exp.DataType.Type.MEDIUMBLOB: "LONG VARBINARY",
        exp.DataType.Type.LONGBLOB: "LONG VARBINARY",
        # Vertica has FLOAT / FLOAT8 / DOUBLE PRECISION, but no DOUBLE
        exp.DataType.Type.DOUBLE: "DOUBLE PRECISION",
    }

    TRANSFORMS = {
        **generator.Generator.TRANSFORMS,
        exp.ApproxDistinct: rename_func("APPROXIMATE_COUNT_DISTINCT"),
        exp.ApproxQuantile: _approx_percentile_sql,
        exp.DateAdd: _timestampadd_sql,
        exp.DateSub: _timestampadd_sql,
        exp.DateDiff: date_delta_sql("DATEDIFF"),
        exp.DateTrunc: timestamptrunc_sql(),
        exp.GroupConcat: _listagg_sql,
        exp.Hex: rename_func("TO_HEX"),
        exp.IntDiv: lambda self, e: self.binary(e, "//"),
        exp.LogicalAnd: rename_func("BOOL_AND"),
        exp.LogicalOr: rename_func("BOOL_OR"),
        exp.NullSafeEQ: lambda self, e: self.binary(e, "<=>"),
        exp.Rand: lambda self, e: self.func("RANDOM"),
        exp.RegexpILike: rename_func("REGEXP_ILIKE"),
        exp.Select: transforms.preprocess([transforms.eliminate_qualify]),
        exp.StrPosition: lambda self, e: strposition_sql(
            self, e, func_name="INSTR", supports_position=True, supports_occurrence=True
        ),
        # No STARTS_WITH / ENDS_WITH in Vertica
        exp.StartsWith: lambda self, e: self.sql(
            exp.EQ(
                this=exp.Left(this=e.this, expression=exp.Length(this=e.expression)),
                expression=e.expression,
            )
        ),
        exp.EndsWith: lambda self, e: self.sql(
            exp.EQ(
                this=exp.Right(this=e.this, expression=exp.Length(this=e.expression)),
                expression=e.expression,
            )
        ),
        exp.StrToDate: lambda self, e: self.func("TO_DATE", e.this, self.format_time(e)),
        exp.StrToTime: lambda self, e: self.func("TO_TIMESTAMP", e.this, self.format_time(e)),
        exp.TimeSlice: lambda self, e: self.func(
            "TIME_SLICE", e.this, e.expression, unit_to_str(e), e.args.get("kind")
        ),
        exp.TimestampDiff: date_delta_sql("TIMESTAMPDIFF"),
        exp.TimestampTrunc: timestamptrunc_sql(),
        exp.TimeToStr: lambda self, e: self.func("TO_CHAR", e.this, self.format_time(e)),
        exp.ToChar: lambda self, e: self.func("TO_CHAR", e.this, e.args.get("format")),
        exp.UnixToTime: lambda self, e: self.func("TO_TIMESTAMP", e.this),
    }

    def ordered_sql(self, expression: exp.Ordered) -> str:
        # Vertica accepts NULLS FIRST/LAST inside OVER (...) but not in a query's ORDER BY
        if isinstance(expression.find_ancestor(exp.Window, exp.Select), exp.Window):
            self.NULL_ORDERING_SUPPORTED = True
            try:
                return super().ordered_sql(expression)
            finally:
                del self.NULL_ORDERING_SUPPORTED
        return super().ordered_sql(expression)

    def filter_sql(self, expression: exp.Filter) -> str:
        # AGG(x) FILTER (WHERE c) is rewritten to AGG(CASE WHEN c THEN x END). The generic
        # rewrite puts * or DISTINCT inside the CASE, which is invalid SQL.
        agg_arg = expression.this.this
        if isinstance(agg_arg, exp.Star):
            agg_arg.replace(exp.Literal.number(1))
        elif isinstance(agg_arg, exp.Distinct):
            cond = expression.expression.this
            for arg in agg_arg.expressions:
                arg.replace(exp.If(this=cond.copy(), true=arg.copy()))
            return self.sql(expression.this)
        return super().filter_sql(expression)

    def concat_sql(self, expression: exp.Concat) -> str:
        # Vertica's CONCAT accepts exactly two arguments, so nest the calls:
        # CONCAT(a, b, c) -> CONCAT(CONCAT(a, b), c). convert_concat_args still applies
        # the source dialect's COALESCE/cast handling to each argument.
        args = self.convert_concat_args(expression)
        if len(args) <= 2:
            return super().concat_sql(expression)
        return reduce(lambda x, y: self.func("CONCAT", x, y), args)

    def currenttimestamp_sql(self, expression: exp.CurrentTimestamp) -> str:
        if expression.args.get("sysdate"):
            return "SYSDATE"

        this = expression.this
        return self.func("CURRENT_TIMESTAMP", this) if this else "CURRENT_TIMESTAMP"
