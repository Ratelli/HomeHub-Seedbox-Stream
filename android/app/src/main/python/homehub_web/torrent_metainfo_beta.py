"""Bencode reader reused from frozen Alpha."""
import re
MAX_METAINFO_BYTES = 2 * 1024**2
MAX_BENCODE_DEPTH = 64
MAX_BENCODE_ITEMS = 200000


class InvalidMetainfo(ValueError):
    pass


class UnsupportedMetainfo(ValueError):
    pass


class BencodeReader:

    def __init__(self, content):

        if (
            not isinstance(content, bytes)
            or not 0 < len(content) <= MAX_METAINFO_BYTES
        ):
            raise InvalidMetainfo(
                "Tamanho do metainfo invalido"
            )

        self.content = content
        self.position = 0
        self.items = 0
        self.info_span = None

    def peek(self):

        if self.position >= len(self.content):
            raise InvalidMetainfo(
                "Metainfo truncado"
            )

        return self.content[self.position:self.position + 1]

    def number(self, delimiter, pattern, maximum):

        end = self.content.find(
            delimiter,
            self.position
        )

        if (
            end < 0
            or end - self.position > maximum
        ):
            raise InvalidMetainfo(
                "Numero bencode invalido"
            )

        raw = self.content[self.position:end]

        if re.fullmatch(pattern, raw) is None:
            raise InvalidMetainfo(
                "Numero bencode nao canonico"
            )

        self.position = end + 1

        return int(raw)

    def read(self, depth=0):

        self.items += 1

        if (
            depth > MAX_BENCODE_DEPTH
            or self.items > MAX_BENCODE_ITEMS
        ):
            raise InvalidMetainfo(
                "Complexidade do metainfo excedida"
            )

        token = self.peek()

        if token == b"i":

            self.position += 1

            return self.number(
                b"e",
                rb"0|-?[1-9][0-9]*",
                20
            )

        if b"0" <= token <= b"9":

            size = self.number(
                b":",
                rb"0|[1-9][0-9]*",
                7
            )

            end = self.position + size

            if end > len(self.content):
                raise InvalidMetainfo(
                    "String bencode truncada"
                )

            value = self.content[self.position:end]

            self.position = end

            return value

        if token == b"l":

            self.position += 1

            result = []

            while self.peek() != b"e":
                result.append(self.read(depth + 1))

            self.position += 1

            return result

        if token == b"d":

            self.position += 1

            result = {}
            previous = None

            while self.peek() != b"e":

                key = self.read(depth + 1)

                if (
                    not isinstance(key, bytes)
                    or (
                        previous is not None
                        and key <= previous
                    )
                ):
                    raise InvalidMetainfo(
                        "Chaves duplicadas ou fora de ordem"
                    )

                previous = key

                start = self.position

                value = self.read(depth + 1)

                if depth == 0 and key == b"info":
                    self.info_span = (
                        start,
                        self.position
                    )

                result[key] = value

            self.position += 1

            return result

        raise InvalidMetainfo(
            "Token bencode invalido"
        )

    def parse(self):

        result = self.read()

        if (
            not isinstance(result, dict)
            or self.position != len(self.content)
            or self.info_span is None
        ):
            raise InvalidMetainfo(
                "Estrutura do metainfo invalida"
            )

        return result


