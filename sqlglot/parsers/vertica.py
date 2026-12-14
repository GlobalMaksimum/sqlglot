from __future__ import annotations

from sqlglot import exp, parser
from sqlglot.dialects.dialect import Dialect, build_date_delta, build_formatted_time
from sqlglot.tokens import TokenType


# https://docs.vertica.com/24.3.x/en/sql-reference/functions/formatting-functions/to-timestamp/
def _build_to_timestamp(args: list, dialect: Dialect) -> exp.UnixToTime | exp.StrToTime:
    if len(args) == 1:
        return exp.UnixToTime.from_arg_list(args)

    return build_formatted_time(exp.StrToTime)(args, dialect)


class VerticaParser(parser.Parser):
    FUNCTIONS = {
        **parser.Parser.FUNCTIONS,
        "APPROXIMATE_COUNT_DISTINCT": exp.ApproxDistinct.from_arg_list,
        # https://docs.vertica.com/24.3.x/en/sql-reference/functions/data-type-specific-functions/datetime-functions/datediff/
        "DATEDIFF": build_date_delta(exp.DateDiff),
        # https://docs.vertica.com/24.3.x/en/sql-reference/functions/data-type-specific-functions/datetime-functions/timestampdiff/
        "TIMESTAMPDIFF": build_date_delta(exp.TimestampDiff),
        "TO_CHAR": build_formatted_time(exp.TimeToStr),
        "TO_DATE": build_formatted_time(exp.StrToDate),
        "TO_TIMESTAMP": _build_to_timestamp,
    }

    FUNCTION_PARSERS = {
        **parser.Parser.FUNCTION_PARSERS,
        # https://docs.vertica.com/24.3.x/en/sql-reference/functions/aggregate-functions/listagg/
        "LISTAGG": lambda self: self._parse_listagg(),
        # https://docs.vertica.com/24.3.x/en/sql-reference/functions/aggregate-functions/approximate-percentile/
        "APPROXIMATE_PERCENTILE": lambda self: self._parse_approximate_percentile(),
    }

    NO_PAREN_FUNCTION_PARSERS = {
        **parser.Parser.NO_PAREN_FUNCTION_PARSERS,
        # https://docs.vertica.com/24.3.x/en/sql-reference/functions/data-type-specific-functions/datetime-functions/sysdate/
        "SYSDATE": lambda self: self.expression(exp.CurrentTimestamp(sysdate=True)),
    }

    UNARY_PARSERS = {
        **parser.Parser.UNARY_PARSERS,
        # `~` is tokenized as RLIKE for the binary regex operator; as a prefix it is
        # bitwise NOT
        TokenType.RLIKE: lambda self: self.expression(exp.BitwiseNot(this=self._parse_unary())),
    }

    def _parse_using_parameters(self) -> dict[str, exp.Expr]:
        # f(arg USING PARAMETERS name=value [, ...])
        params: dict[str, exp.Expr] = {}
        if self._match_text_seq("USING", "PARAMETERS"):
            for param in self._parse_csv(self._parse_assignment):
                if isinstance(param, exp.EQ):
                    params[param.this.name.lower()] = param.expression
        return params

    def _parse_listagg(self) -> exp.GroupConcat:
        distinct = self._match(TokenType.DISTINCT)
        this = self._parse_disjunction()
        if distinct:
            this = self.expression(exp.Distinct(expressions=[this]))
        separator = self._parse_using_parameters().get("separator")

        index = self._index
        if self._match(TokenType.R_PAREN) and self._match_text_seq("WITHIN", "GROUP"):
            # The closing paren of WITHIN GROUP (...) is matched by the caller
            self._match_l_paren()
            this = self._parse_order(this=this)
        else:
            self._retreat(index)

        return self.expression(exp.GroupConcat(this=this, separator=separator))

    def _parse_approximate_percentile(self) -> exp.ApproxQuantile:
        this = self._parse_disjunction()
        quantile = self._parse_using_parameters().get("percentiles")
        if quantile and quantile.is_string:
            try:
                float(quantile.name)
                quantile = exp.Literal.number(quantile.name)
            except ValueError:
                pass  # several percentiles ('0.25,0.75'): keep the string as written
        return self.expression(exp.ApproxQuantile(this=this, quantile=quantile))
