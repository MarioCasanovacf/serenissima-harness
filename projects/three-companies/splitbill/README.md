# splitbill

Split shared expenses: who pays whom.

`amounts.py` converts amounts such as `1,234.50` to integer cents and back.

`ledger.py` reads `payer,amount,shared_by` CSV rows such as `Ana,12.50,Ana;Luis` and returns amounts in cents.

Run the example from the project directory with Python 3.9 or later.

```console
$ python3 cli.py example.csv
Marta pays Ana 21.34
Marta pays Luis 0.83
Pedro pays Ana 24.16
```

Replace `example.csv` with your UTF-8 CSV file. List everyone sharing each expense in `shared_by`, including the payer only if they share the cost. Any leftover cents go to the first names in that list, one cent each.
