import sys

from docx import Document

sys.stdout.reconfigure(encoding="utf-8")

path = r"C:\Users\hong2\Desktop\26创翼实验室招新C语言终结性考核V1.1(1).docx"
doc = Document(path)

print("PARAGRAPHS")
for index, paragraph in enumerate(doc.paragraphs):
    if paragraph.text.strip():
        print(f"{index}: {paragraph.text}")

print(f"TABLES {len(doc.tables)}")
for table_index, table in enumerate(doc.tables):
    print(f"TABLE {table_index}")
    for row in table.rows:
        print(" | ".join(cell.text.replace("\n", " / ") for cell in row.cells))
