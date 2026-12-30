"""Read shared expenses from CSV."""

import csv
import io

from amounts import parse


def read(path):
    expenses = []
    with open(path, "rb") as binary:
        data = binary.read()
    try:
        # Decoded whole: a streaming decoder reads ahead and loses the bad line.
        text = data.decode("utf-8").removeprefix("\ufeff")
    except UnicodeDecodeError as error:
        line = len((data[:error.start] + b".").splitlines())
        raise ValueError(f"line {line}: not valid UTF-8") from error
    with io.StringIO(text, newline="") as source:
        reader = csv.reader(source, strict=True)
        line = 1
        try:
            if next(reader, None) != ["payer", "amount", "shared_by"]:
                raise ValueError("expected header payer,amount,shared_by")
            line = reader.line_num + 1
            for row in reader:
                if len(row) != 3:
                    raise ValueError("expected three fields")
                payer, amount, shared = row
                names = [name.strip() for name in shared.split(";")]
                if not payer.strip():
                    raise ValueError("missing payer")
                if not all(names):
                    raise ValueError("missing name in shared_by")
                expenses.append((payer.strip(), parse(amount), names))
                line = reader.line_num + 1
        except (ValueError, csv.Error) as error:
            raise ValueError(f"line {line}: {error}") from error
    return expenses
