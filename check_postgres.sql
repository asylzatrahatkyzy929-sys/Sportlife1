-- SportLife деректерін тексеру
SELECT id, name, email, role, age, height_cm, weight_kg, fitness_goal FROM users ORDER BY id DESC;
SELECT id, name, category, level, video_path FROM exercise_library ORDER BY id DESC;
SELECT w.id, u.email, w.title, w.category, w.day, w.minutes, w.done
FROM workouts AS w JOIN users AS u ON u.id=w.user_id ORDER BY w.id DESC;
SELECT COUNT(*) AS users_count FROM users;
SELECT COUNT(*) AS exercises_count FROM exercise_library;
SELECT COUNT(*) AS workouts_count FROM workouts;
