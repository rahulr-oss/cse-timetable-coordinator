import openpyxl
from psycopg2.extras import execute_values


def _parse_faculty_header(raw_header):
    """Extract Emp ID and Faculty Name from 'Emp ID-Name'."""
    text = str(raw_header).strip()
    if '-' in text:
        emp_id, emp_name = text.split('-', 1)
        return emp_id.strip(), emp_name.strip()
    return text, text


def _build_merge_map(ws):
    """Map every (row, col) in a merged range to its top-left coordinates and column span."""
    merge_map = {}
    for rng in ws.merged_cells.ranges:
        span_cols = rng.max_col - rng.min_col + 1
        for r in range(rng.min_row, rng.max_row + 1):
            for c in range(rng.min_col, rng.max_col + 1):
                merge_map[(r, c)] = (
                    rng.min_row,
                    rng.min_col,
                    rng.max_row,
                    rng.max_col,
                    span_cols,
                )
    return merge_map


def _get_cell_value(ws, r, c, merge_map):
    """Return cell value, reading from top-left cell if (r, c) is part of a merge."""
    if (r, c) in merge_map:
        min_r, min_c, _, _, _ = merge_map[(r, c)]
        return ws.cell(min_r, min_c).value
    return ws.cell(r, c).value


def process_excel(filepath, db_conn):
    try:
        wb = openpyxl.load_workbook(filepath, data_only=True)
        if 'Faculty Timetables' not in wb.sheetnames:
            return False, "Import failed: Sheet 'Faculty Timetables' not found."

        ws = wb['Faculty Timetables']
        merge_map = _build_merge_map(ws)

        day_map = {
            'Mon': 'Monday', 'Monday': 'Monday',
            'Tue': 'Tuesday', 'Tuesday': 'Tuesday',
            'Wed': 'Wednesday', 'Wednesday': 'Wednesday',
            'Thu': 'Thursday', 'Thursday': 'Thursday',
            'Fri': 'Friday', 'Friday': 'Friday',
            'Sat': 'Saturday', 'Saturday': 'Saturday',
        }

        # Excel columns B (2) through I (9) map to Periods 1 through 8
        # where col 5 (Period 4) is LUNCH* 12:10-01:10
        col_to_period = {
            2: 1,
            3: 2,
            4: 3,
            5: 4,
            6: 5,
            7: 6,
            8: 7,
            9: 8,
        }

        faculty_records = {}
        timetable_records = []

        max_row = ws.max_row
        row_idx = 1

        while row_idx <= max_row:
            cell_a = ws.cell(row_idx, 1).value
            if cell_a is None or str(cell_a).strip() == "":
                row_idx += 1
                continue

            next_cell_a = (
                str(ws.cell(row_idx + 1, 1).value).strip()
                if (row_idx + 1 <= max_row and ws.cell(row_idx + 1, 1).value is not None)
                else ""
            )

            # Faculty block: row_idx (Emp ID-Name), row_idx+1 ('Day /Period'),
            # row_idx+2 .. row_idx+7 (Mon..Sat), followed by 1 blank row
            if 'day' in next_cell_a.lower():
                emp_id, emp_name = _parse_faculty_header(cell_a)
                if emp_id:
                    faculty_records[emp_id] = emp_name

                for day_offset in range(2, 8):
                    r_pos = row_idx + day_offset
                    if r_pos > max_row:
                        break

                    raw_day = ws.cell(r_pos, 1).value
                    if raw_day is None:
                        continue

                    day_key = str(raw_day).strip()
                    if day_key not in day_map:
                        continue

                    norm_day = day_map[day_key]
                    processed_in_row = set()

                    for col_idx in range(2, 10):
                        if col_idx in processed_in_row:
                            continue

                        val = _get_cell_value(ws, r_pos, col_idx, merge_map)
                        if val is None:
                            continue

                        val_str = str(val).strip()
                        if val_str == "" or val_str.upper() == "LUNCH":
                            continue

                        # Determine all columns covered by this cell (1 for single, 2+ for merged)
                        if (r_pos, col_idx) in merge_map:
                            _, min_c, _, max_c, _ = merge_map[(r_pos, col_idx)]
                            covered_cols = list(range(min_c, max_c + 1))
                        else:
                            covered_cols = [col_idx]

                        # Mark every spanned period as occupied (so 2 merged cols = 2 classes)
                        for c_item in covered_cols:
                            processed_in_row.add(c_item)
                            if c_item in col_to_period:
                                period_num = col_to_period[c_item]
                                timetable_records.append(
                                    (emp_id, norm_day, period_num, val_str, True)
                                )

                # 8 rows for faculty block + 1 blank separator row = 9 rows
                row_idx += 9
            else:
                row_idx += 1

        faculty_rows = []
        for fid, fname in faculty_records.items():
            workload = sum(
                1 for rec in timetable_records if rec[0] == fid and rec[4] is True
            )
            faculty_rows.append((fid, fname, workload))

        with db_conn.cursor() as cursor:
            cursor.execute('DELETE FROM timetable;')
            cursor.execute('DELETE FROM faculty;')

            if faculty_rows:
                execute_values(
                    cursor,
                    'INSERT INTO faculty (id, name, weekly_workload) VALUES %s',
                    faculty_rows,
                )

            if timetable_records:
                execute_values(
                    cursor,
                    '''INSERT INTO timetable
                       (faculty_id, day, period, subject_details, is_occupied)
                       VALUES %s''',
                    timetable_records,
                )

        db_conn.commit()
        return (
            True,
            f"Success: Imported {len(faculty_records)} faculty members and "
            f"{len(timetable_records)} class periods into Neon PostgreSQL.",
        )
    except Exception as e:
        db_conn.rollback()
        return False, f"Import failed: {str(e)}"