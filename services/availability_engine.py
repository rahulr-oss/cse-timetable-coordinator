def search_availability(day, period, db_conn):
    query = '''
        SELECT
            f.id,
            f.name,
            f.weekly_workload,
            (
                SELECT COUNT(*)
                FROM timetable t_day
                WHERE t_day.faculty_id = f.id
                  AND t_day.day = %s
                  AND t_day.is_occupied = TRUE
            ) AS day_workload
        FROM faculty f
        WHERE
            f.id NOT IN (
                SELECT faculty_id
                FROM timetable
                WHERE day = %s AND period = %s AND is_occupied = TRUE
            )
            AND (
                SELECT COUNT(*)
                FROM timetable
                WHERE faculty_id = f.id AND day = %s AND is_occupied = TRUE
            ) <= 4
        ORDER BY day_workload ASC, f.weekly_workload ASC, f.name ASC;
    '''
    with db_conn.cursor() as cursor:
        cursor.execute(query, (day, day, period, day))
        return cursor.fetchall()