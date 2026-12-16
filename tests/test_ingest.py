import io
import json

import pytest
from openpyxl import Workbook

from oikko_email.ingest import IngestError, Mapping, detect_mapping, read_table, records


def mapped(table) -> dict:
    mapping = detect_mapping(table)
    return {name: table.columns[i] for name, i in mapping.fields.items() if i is not None}


def test_standard_people_export():
    data = b"First Name,Last Name,Company,Website,Email\nJane,Doe,Acme Inc,https://acme.com,\n"
    table = read_table(data, "people.csv")
    assert mapped(table) == {
        "first_name": "First Name",
        "last_name": "Last Name",
        "company": "Company",
        "website": "Website",
        "email": "Email",
    }
    assert detect_mapping(table).modes() == ["verify", "find", "find_then_verify"]


def test_company_list_like_the_logistics_sample():
    data = (
        b"Company Name,Company Category,Website,Official Business Email,Official Business Phone,"
        b"City,State\nAcme Trucking LLC,Trucking,www.acmetrucking.com,info@acmetrucking.com,"
        b"555-0100,Dallas,TX\nBeta Logistics Inc,Freight,,dispatch@betalog.com,555-0101,Austin,TX\n"
    )
    table = read_table(data)
    got = mapped(table)
    assert got["email"] == "Official Business Email"
    assert got["company"] == "Company Name"
    assert got["website"] == "Website"
    assert "full_name" not in got and "first_name" not in got
    mapping = detect_mapping(table)
    assert mapping.modes() == ["verify"]  # no person names: the finder needs a person


def test_headerless_name_and_domain_rows():
    table = read_table(b"Jane Doe,acme.com\nJohn Smith,beta.io\nMaria Garcia,gamma.co\n")
    assert not table.has_header
    assert table.columns == ["Column 1", "Column 2"]
    assert mapped(table) == {"full_name": "Column 1", "domain": "Column 2"}
    assert [r.source_row for r in records(table, detect_mapping(table))] == [1, 2, 3]


def test_semicolon_latin1_spanish_headers():
    data = "Nombre;Apellido;Empresa;Correo electrónico\nJosé;Núñez;Comercial SA;\n".encode("cp1252")
    table = read_table(data)
    assert table.delimiter == ";" and table.encoding == "cp1252"
    assert mapped(table) == {
        "first_name": "Nombre",
        "last_name": "Apellido",
        "company": "Empresa",
        "email": "Correo electrónico",
    }
    assert table.rows[0][:2] == ["José", "Núñez"]


def test_tsv_with_bom_and_generic_headers_uses_content():
    data = "﻿col_a\tcol_b\tcol_c\nx@acme.com\tJane Doe\thttps://acme.com\n".encode()
    table = read_table(data, "export.tsv")
    assert table.columns[0] == "col_a"
    assert mapped(table) == {"email": "col_a", "full_name": "col_b", "website": "col_c"}


def test_xlsx():
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Full Name", "Organization", "Domain"])
    sheet.append(["Jane Doe", "Acme", "acme.com"])
    sheet.append([None, None, None])
    buffer = io.BytesIO()
    workbook.save(buffer)
    table = read_table(buffer.getvalue(), "leads.xlsx")
    assert table.format == "xlsx" and len(table.rows) == 1
    assert mapped(table) == {
        "full_name": "Full Name",
        "company": "Organization",
        "domain": "Domain",
    }


def test_json_objects_and_strings():
    objects = json.dumps([{"name": "Jane Doe", "domain": "acme.com"}, {"name": "Bo Li"}]).encode()
    table = read_table(objects)
    assert table.columns == ["name", "domain"] and table.rows[1] == ["Bo Li", ""]
    strings = read_table(b'["a@acme.com", "b@acme.com"]')
    assert mapped(strings) == {"email": "Column 1"}


def test_pasted_emails_one_per_line():
    table = read_table(b"a@acme.com\nb@beta.io\n\n")
    assert len(table.rows) == 2 and mapped(table) == {"email": "Column 1"}


def test_duplicate_and_blank_headers_get_unique_names():
    table = read_table(b"Email,,Email\na@acme.com,x,b@acme.com\n")
    assert table.columns == ["Email", "Column 2", "Email (2)"]


def test_user_override_and_errors():
    table = read_table(b"Person,Org\nJane Doe,acme.com\n")
    mapping = Mapping.from_columns(table.columns, {"full_name": "Person", "domain": 1})
    assert mapping.can_find
    assert next(records(table, mapping)).values["domain"] == "acme.com"
    with pytest.raises(ValueError):
        Mapping.from_columns(table.columns, {"full_name": "Missing"})
    with pytest.raises(IngestError):
        read_table(b"\n\n")
    with pytest.raises(IngestError):
        read_table(b"{}")


def test_headerless_lead_export_with_labels_links_and_locations():
    people = [
        ("Ann Archer", "Owner", "Archer Cleaning Services", "archerclean.com", "Austin, Texas"),
        ("Ben Boyle", "CEO", "Boyle & Sons", "boylesons.com", "Reno, Nevada"),
        ("Cara Cole", "Founder & CEO", "Cole Janitorial LLC", "colejan.com", "Boise, Idaho"),
        ("Dan Diaz", "Chief Executive Officer", "Bright Floors Inc", "brightfloors.com", "Tampa"),
        ("Eve Ellis", "President", "Ellis Group", "ellisgroup.com", "Salem, Oregon"),
        ("Finn Ford", "Co-Founder", "Northside Care", "northsidecare.com", "Miami, Florida"),
    ]
    rows = []
    for i, (name, title, company, domain, place) in enumerate(people):
        first, last = name.split()
        rows.append(
            f"2026-12-12,{i % 2},US cleaning services owners,{name},{first},{last},{title},"
            f'{company},{domain},"{place}, United States",United States,linkedin.com/in/person{i},'
            f"guess{i}@{domain},first,a@{domain} | b@{domain},Lead Tool export,ok"
        )
    table = read_table("\n".join(rows).encode(), "leads.csv")
    assert not table.has_header and len(table.rows) == 6
    found = {
        name: index for name, index in detect_mapping(table).fields.items() if index is not None
    }
    assert found == {
        "first_name": 4, "last_name": 5, "title": 6, "company": 7, "domain": 8,
        "country": 10, "linkedin_url": 11, "email": 12,
    }  # fmt: skip
