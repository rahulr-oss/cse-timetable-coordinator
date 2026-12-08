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
                  AND t_day.day = ?
                  AND t_day.is_occupied = 1
            ) AS day_workload
        FROM faculty f
        WHERE
            f.id NOT IN (
                SELECT faculty_id
                FROM timetable
                WHERE day = ? AND period = ? AND is_occupied = 1
            )
            AND (
                SELECT COUNT(*)
                FROM timetable
                WHERE faculty_id = f.id AND day = ? AND is_occupied = 1
            ) <= 4
        ORDER BY day_workload ASC, f.weekly_workload ASC, f.name ASC
    '''
    return db_conn.execute(query, (day, day, period, day)).fetchall()