import re
from html.parser import HTMLParser
from ipaddress import ip_address

class MediaStatusParser(HTMLParser):

    def __init__(self):

        super().__init__()

        self.rows = []
        self.row = None
        self.cell = None
        self.text = []

    def handle_starttag(self, tag, attrs):

        if tag == "tr":
            self.row = []

        elif tag in ("td", "th"):
            self.cell = []

    def handle_data(self, data):

        self.text.append(data.strip())

        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):

        if tag in ("td", "th"):

            if self.row is not None and self.cell is not None:

                self.row.append(
                    "".join(self.cell).strip()
                )

            self.cell = None

        elif tag == "tr":

            if self.row is not None:
                self.rows.append(self.row)

            self.row = None


def parse_media_status(html):

    parser = MediaStatusParser()

    parser.feed(html)
    parser.close()

    library = {}

    clients = []

    fields = {

        "Audio files": "audio",

        "Video files": "videos",

        "Image files": "images"

    }

    for row in parser.rows:

        if len(row) == 2 and row[0] in fields:

            library[fields[row[0]]] = int(row[1])

        elif len(row) == 5 and row[0].isdigit():

            mac = row[3]

            if mac.upper() == "FF:FF:FF:FF:FF:FF":
                mac = None

            clients.append({

                "id": int(row[0]),

                "type": row[1],

                "ip_address": row[2],

                "mac_address": mac,

                "connections": int(row[4]),

                "is_loopback": ip_address(
                    row[2]
                ).is_loopback

            })

    if not all(
        field in library
        for field in fields.values()
    ):

        raise ValueError(
            "Biblioteca de midia nao reconhecida"
        )

    library["total"] = sum(library.values())

    text = " ".join(parser.text)

    version_match = re.search(
        r"MiniDLNA\s+(\d+(?:\.\d+)+)",
        text
    )

    connections_match = re.search(
        r"(\d+)\s+connections?\s+currently open",
        text,
        re.IGNORECASE
    )

    if connections_match is None:

        raise ValueError(
            "Quantidade de conexoes nao encontrada"
        )

    return {

        "version": (
            version_match.group(1)
            if version_match
            else None
        ),

        "library": library,

        "clients": clients,

        "known_clients": len(clients),

        "connections_open": int(
            connections_match.group(1)
        )

    }
