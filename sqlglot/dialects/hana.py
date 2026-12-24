from sqlglot import generator
from sqlglot.dialects.dialect import Dialect
from sqlglot.tokens import Tokenizer, TokenType


class HANA(Dialect):
    class Tokenizer(Tokenizer):
        KEYWORDS = {
            **Tokenizer.KEYWORDS,
            "NVARCHAR": TokenType.VARCHAR,
            "ALPHANUM": TokenType.VARBINARY,
        }

    class Generator(generator.Generator):
        # No CLUSTER BY / DISTRIBUTE BY / SORT BY
        AFTER_HAVING_MODIFIER_TRANSFORMS = generator.AFTER_HAVING_MODIFIER_TRANSFORMS

        TRANSFORMS = {
            **generator.Generator.TRANSFORMS,
            # Add HANA-specific transformations here
        }
