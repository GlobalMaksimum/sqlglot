from sqlglot import exp
from tests.dialects.test_dialect import Validator


class TestVertica(Validator):
    dialect = "vertica"

    def test_vertica(self):
        self.validate_identity('SELECT "col" FROM "t"')

        self.validate_all(
            # Vertica only accepts NULLS FIRST/LAST inside OVER (...), so it becomes a sort key
            "SELECT fname, lname, age FROM person ORDER BY age DESC, fname ASC, CASE WHEN lname IS NULL THEN 1 ELSE 0 END DESC, lname",
            read={
                "hive": "SELECT fname, lname, age FROM person ORDER BY age DESC NULLS FIRST, fname ASC NULLS LAST, lname",
            },
        )
        self.validate_all(
            "SELECT fname FROM person ORDER BY age DESC, fname",
            write={
                "hive": "SELECT fname FROM person ORDER BY age DESC NULLS FIRST, fname NULLS LAST"
            },
        )

        # Vertica's CONCAT takes exactly two arguments
        self.validate_identity("SELECT CONCAT(a, b)")
        self.validate_identity(
            "SELECT CONCAT(a, b, c, d)", "SELECT CONCAT(CONCAT(CONCAT(a, b), c), d)"
        )
        self.validate_all(
            "SELECT CONCAT(CONCAT(a, '-'), b)",
            read={
                "mysql": "SELECT CONCAT(a, '-', b)",
                "trino": "SELECT CONCAT(a, '-', b)",
            },
        )
        self.validate_all(
            "SELECT CONCAT(CONCAT(COALESCE(a, ''), '-'), COALESCE(b, ''))",
            read={"postgres": "SELECT CONCAT(a, '-', b)"},
        )
        self.validate_all("SELECT a", read={"trino": "SELECT CONCAT(a)"})

        # Vertica has no TEXT type
        self.validate_all(
            "SELECT CAST(x AS VARCHAR(65000))",
            read={
                "postgres": "SELECT CAST(x AS TEXT)",
                "duckdb": "SELECT CAST(x AS TEXT)",
            },
        )
        self.validate_all(
            "CREATE TABLE t (c VARCHAR(65000))",
            read={"postgres": "CREATE TABLE t (c TEXT)"},
        )
        self.validate_identity("SELECT CAST(x AS VARCHAR)")
        self.validate_identity("SELECT CAST(x AS LONG VARCHAR)")
        self.validate_identity("SELECT CAST(x AS LONG VARBINARY)")
        self.validate_identity("SELECT CAST(x AS FLOAT8)", "SELECT CAST(x AS DOUBLE PRECISION)")
        self.validate_all(
            "CREATE TABLE t (a VARCHAR(255), b LONG VARCHAR, c LONG VARBINARY, d DOUBLE PRECISION)",
            read={"mysql": "CREATE TABLE t (a TINYTEXT, b LONGTEXT, c LONGBLOB, d DOUBLE)"},
        )

        # Operators
        self.validate_identity("SELECT a // b")
        self.validate_all("SELECT a // b", read={"duckdb": "SELECT a // b"})
        self.validate_identity("SELECT a ~ 'x'", "SELECT REGEXP_LIKE(a, 'x')")
        self.validate_identity("SELECT a ~* 'x'", "SELECT REGEXP_ILIKE(a, 'x')")
        self.validate_identity("SELECT ~a").assert_is(exp.Select).selects[0].assert_is(
            exp.BitwiseNot
        )
        self.validate_identity("SELECT |/ 16", "SELECT SQRT(16)")
        self.validate_identity("SELECT ||/ 27", "SELECT CBRT(27)")
        self.validate_all("SELECT a <=> b", read={"postgres": "SELECT a IS NOT DISTINCT FROM b"})

        # NULLS FIRST/LAST is only valid inside OVER (...)
        self.validate_all(
            "SELECT a FROM t ORDER BY CASE WHEN a IS NULL THEN 1 ELSE 0 END DESC, a",
            read={"postgres": "SELECT a FROM t ORDER BY a NULLS FIRST"},
        )
        self.validate_all(
            "SELECT ROW_NUMBER() OVER (ORDER BY a NULLS FIRST) FROM t",
            read={"postgres": "SELECT ROW_NUMBER() OVER (ORDER BY a NULLS FIRST) FROM t"},
        )

        # Functions without a direct Vertica counterpart
        self.validate_all("SELECT INSTR(a, 'x')", read={"postgres": "SELECT STRPOS(a, 'x')"})
        # Trino's third STRPOS argument is the occurrence
        self.validate_all("SELECT INSTR(a, 'x', 1, 2)", read={"trino": "SELECT STRPOS(a, 'x', 2)"})
        self.validate_identity("SELECT INSTR(a, 'x')")
        self.validate_all("SELECT TO_HEX(a)", read={"trino": "SELECT TO_HEX(a)"})
        self.validate_all("SELECT RANDOM()", read={"mysql": "SELECT RAND()"})
        self.validate_all(
            "SELECT LEFT(a, LENGTH('x')) = 'x', RIGHT(a, LENGTH('x')) = 'x'",
            read={"duckdb": "SELECT STARTS_WITH(a, 'x'), ENDS_WITH(a, 'x')"},
        )
        self.validate_all(
            "SELECT BOOL_AND(a), BOOL_OR(a) FROM t",
            read={"postgres": "SELECT BOOL_AND(a), BOOL_OR(a) FROM t"},
        )
        self.validate_all(
            "SELECT TO_CHAR(d, 'YYYY-MM')",
            read={"": "SELECT TO_CHAR(d, 'YYYY-MM')"},
        )

        # Dates
        self.validate_all(
            "SELECT TIMESTAMPADD(DAY, 1, d), TIMESTAMPADD(MONTH, -2, d)",
            read={"bigquery": "SELECT DATE_ADD(d, INTERVAL 1 DAY), DATE_SUB(d, INTERVAL 2 MONTH)"},
        )
        self.validate_all(
            "SELECT DATE_TRUNC('DAY', ts)",
            read={"postgres": "SELECT DATE_TRUNC('day', ts)"},
        )
        self.validate_identity("SELECT TIME_SLICE(ts, 5, 'MINUTE')")
        self.validate_identity("SELECT TIME_SLICE(ts, 5, 'MINUTE', 'END')")

        # Aggregates
        self.validate_all(
            "SELECT LISTAGG(a USING PARAMETERS separator=',') WITHIN GROUP (ORDER BY a) FROM t",
            read={"postgres": "SELECT STRING_AGG(a, ',' ORDER BY a) FROM t"},
        )
        self.validate_identity("SELECT LISTAGG(a) FROM t")
        self.validate_identity(
            "SELECT LISTAGG(DISTINCT a USING PARAMETERS separator='|') WITHIN GROUP (ORDER BY a) FROM t"
        )
        self.validate_identity(
            "SELECT APPROXIMATE_PERCENTILE(a USING PARAMETERS percentiles='0.5') FROM t"
        ).selects[0].assert_is(exp.ApproxQuantile)
        self.validate_identity(
            "SELECT APPROXIMATE_PERCENTILE(a USING PARAMETERS percentiles='0.25,0.75') FROM t"
        )
        self.validate_all(
            "SELECT APPROXIMATE_PERCENTILE(a USING PARAMETERS percentiles='0.5') FROM t",
            read={"trino": "SELECT APPROX_PERCENTILE(a, 0.5) FROM t"},
        )
        self.validate_all(
            "SELECT COUNT(CASE WHEN c THEN 1 END), COUNT(DISTINCT CASE WHEN c THEN a ELSE NULL END), SUM(CASE WHEN c THEN a ELSE NULL END) FROM t",
            read={
                "postgres": "SELECT COUNT(*) FILTER (WHERE c), COUNT(DISTINCT a) FILTER (WHERE c), SUM(a) FILTER (WHERE c) FROM t"
            },
        )

        # Query shapes
        self.validate_all(
            "SELECT a FROM (SELECT a, ROW_NUMBER() OVER (ORDER BY a) AS _w FROM t) AS _t WHERE _w = 1",
            read={"snowflake": "SELECT a FROM t QUALIFY ROW_NUMBER() OVER (ORDER BY a) = 1"},
        )
        self.validate_all(
            "SELECT * FROM (SELECT 1 AS x, 'a' AS y UNION ALL SELECT 2, 'b') AS t",
            read={"postgres": "SELECT * FROM (VALUES (1, 'a'), (2, 'b')) AS t(x, y)"},
        )

        self.validate_identity("SELECT APPROXIMATE_COUNT_DISTINCT(x)")
        self.validate_identity("SELECT APPROXIMATE_COUNT_DISTINCT(x, 2.0)")

        self.validate_identity("SYSDATE").assert_is(exp.CurrentTimestamp)
        self.validate_identity("SELECT SYSDATE")

        self.validate_identity("SELECT DATEDIFF(YEAR, a, b)")
        self.validate_all(
            "SELECT DATEDIFF(YEAR, a, b)",
            read={"snowflake": "SELECT DATEDIFF(year, a, b)"},
        )

        self.validate_identity("SELECT TIMESTAMPDIFF(HOUR, a, b)")

        self.validate_identity("SELECT TO_CHAR(x, 'YYYY-MM-DD')")
        self.validate_identity("SELECT TO_DATE(x, 'YYYY-MM-DD')")
        self.validate_identity("SELECT TO_TIMESTAMP(1234567890)")
        self.validate_identity("SELECT TO_TIMESTAMP(x, 'YYYY-MM-DD HH24:MI:SS')")
