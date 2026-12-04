import csv
import io
import math
import zipfile
from datetime import date, datetime, time
from decimal import Decimal
from xml.etree.ElementTree import ParseError

import pandas as pd
from django.conf import settings
from django.template.defaultfilters import filesizeformat
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException


class DatasetValidationError(Exception):
    def __init__(self, message, *, status_code=400, worksheets=None):
        super().__init__(message)
        self.status_code = status_code
        self.worksheets = worksheets or []


def inspect_uploaded_dataset(uploaded_file, selected_worksheet=""):
    file_size = uploaded_file.size
    if file_size > settings.DATASET_MAX_UPLOAD_SIZE:
        raise DatasetValidationError(
            "The selected file exceeds the {} upload limit.".format(
                filesizeformat(settings.DATASET_MAX_UPLOAD_SIZE)
            ),
            status_code=413,
        )

    extension = (
        uploaded_file.name.rsplit(".", 1)[-1].lower()
        if "." in uploaded_file.name
        else ""
    )
    if extension not in {"csv", "xlsx"}:
        raise DatasetValidationError("Upload a CSV or .xlsx Excel file.")

    if extension == "csv":
        return _inspect_csv(uploaded_file, file_size)
    return _inspect_workbook(uploaded_file, file_size, selected_worksheet)


def _inspect_csv(uploaded_file, file_size):
    uploaded_file.seek(0)
    content = uploaded_file.read()
    uploaded_file.seek(0)
    if not content:
        raise DatasetValidationError("The CSV file is empty.")
    if b"\x00" in content:
        raise DatasetValidationError("The selected file is not a valid text CSV.")

    encoding = None
    text = None
    for candidate in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            text = content.decode(candidate)
            encoding = candidate
            break
        except UnicodeDecodeError:
            continue

    sample = text[:8192]
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=",\t;|").delimiter
    except csv.Error:
        delimiter = ","

    try:
        header = pd.read_csv(
            io.BytesIO(content),
            sep=delimiter,
            encoding=encoding,
            nrows=0,
            dtype=str,
        )
        columns = [str(column) for column in header.columns]
        if not columns:
            raise DatasetValidationError("The CSV file does not contain columns.")

        row_count = 0
        preview_rows = []
        reader = pd.read_csv(
            io.BytesIO(content),
            sep=delimiter,
            encoding=encoding,
            chunksize=10000,
            dtype=str,
        )
        for chunk in reader:
            row_count += len(chunk)
            remaining = 10 - len(preview_rows)
            if remaining > 0:
                preview_rows.extend(
                    [
                        [None if pd.isna(value) else str(value) for value in row]
                        for row in chunk.head(remaining).itertuples(
                            index=False,
                            name=None,
                        )
                    ]
                )
    except DatasetValidationError:
        raise
    except (
        pd.errors.EmptyDataError,
        pd.errors.ParserError,
        UnicodeError,
        ValueError,
    ) as error:
        raise DatasetValidationError(
            "The CSV file is malformed or could not be decoded."
        ) from error

    if row_count == 0:
        raise DatasetValidationError(
            "The CSV file has a header but contains no data rows."
        )

    return {
        "file_format": "csv",
        "file_size": file_size,
        "worksheet_names": [],
        "selected_worksheet": "",
        "requires_worksheet": False,
        "row_count": row_count,
        "column_count": len(columns),
        "preview_columns": columns,
        "preview_data": preview_rows,
        "encoding": encoding,
        "delimiter": delimiter,
    }


def _inspect_workbook(uploaded_file, file_size, selected_worksheet):
    uploaded_file.seek(0)
    try:
        with zipfile.ZipFile(uploaded_file) as archive:
            files = archive.infolist()
            if "xl/workbook.xml" not in archive.namelist():
                raise DatasetValidationError(
                    "The .xlsx file is not a valid Excel workbook."
                )
            expanded_size = sum(file.file_size for file in files)
            if expanded_size > settings.DATASET_MAX_UNCOMPRESSED_SIZE:
                raise DatasetValidationError(
                    "The workbook expands beyond the permitted processing limit.",
                    status_code=413,
                )
    except DatasetValidationError:
        raise
    except (zipfile.BadZipFile, OSError, ValueError) as error:
        raise DatasetValidationError(
            "The Excel workbook is corrupted or invalid."
        ) from error
    finally:
        uploaded_file.seek(0)

    workbook = None
    try:
        workbook = load_workbook(
            uploaded_file,
            read_only=True,
            data_only=True,
            keep_links=False,
        )
        worksheet_names = workbook.sheetnames
        if not worksheet_names:
            raise DatasetValidationError("The workbook does not contain worksheets.")

        if selected_worksheet and selected_worksheet not in worksheet_names:
            raise DatasetValidationError(
                "Choose a worksheet from this workbook.",
                worksheets=worksheet_names,
            )
        if not selected_worksheet and len(worksheet_names) > 1:
            return {
                "file_format": "xlsx",
                "file_size": file_size,
                "worksheet_names": worksheet_names,
                "selected_worksheet": "",
                "requires_worksheet": True,
                "row_count": 0,
                "column_count": 0,
                "preview_columns": [],
                "preview_data": [],
            }

        selected = selected_worksheet or worksheet_names[0]
        worksheet = workbook[selected]
        columns = []
        preview_rows = []
        row_count = 0

        for values in worksheet.iter_rows(values_only=True):
            row = list(values)
            while row and _is_empty(row[-1]):
                row.pop()
            if not row or all(_is_empty(value) for value in row):
                continue

            if not columns:
                columns = [
                    str(value).strip() if not _is_empty(value) else f"Column {index + 1}"
                    for index, value in enumerate(row)
                ]
                continue

            if len(row) > len(columns):
                columns.extend(
                    f"Column {index + 1}"
                    for index in range(len(columns), len(row))
                )
                for preview in preview_rows:
                    preview.extend([None] * (len(columns) - len(preview)))

            row_count += 1
            if len(preview_rows) < 10:
                preview_rows.append(
                    [_json_safe(row[index]) if index < len(row) else None
                     for index in range(len(columns))]
                )
    except DatasetValidationError:
        raise
    except (
        InvalidFileException,
        IndexError,
        KeyError,
        OSError,
        ParseError,
        RuntimeError,
        TypeError,
        ValueError,
        EOFError,
        zipfile.BadZipFile,
    ) as error:
        raise DatasetValidationError(
            "The Excel workbook is corrupted or could not be read."
        ) from error
    finally:
        if workbook is not None:
            workbook.close()

    if not columns:
        raise DatasetValidationError(
            "The selected worksheet does not contain a header row."
        )
    if row_count == 0:
        raise DatasetValidationError(
            "The selected worksheet has a header but contains no data rows.",
            worksheets=worksheet_names,
        )

    return {
        "file_format": "xlsx",
        "file_size": file_size,
        "worksheet_names": worksheet_names,
        "selected_worksheet": selected,
        "requires_worksheet": False,
        "row_count": row_count,
        "column_count": len(columns),
        "preview_columns": columns,
        "preview_data": preview_rows,
    }


def _is_empty(value):
    return value is None or (isinstance(value, str) and not value.strip())


def _json_safe(value):
    if value is None:
        return None
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    if hasattr(value, "item"):
        return _json_safe(value.item())
    return str(value)
