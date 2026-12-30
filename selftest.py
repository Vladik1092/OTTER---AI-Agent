"""
Самопроверка цепочки "состояние → промпт" и прочих склеек.

Запуск:  python selftest.py
Выход:   0 — всё зелёное, 1 — есть провалы.

Проверяем ровно то, что уже один раз ломалось молча:
  1) .otter_state.md существует и читается;
  2) то, что мы только что записали в state, реально попадает в промпт,
     который уходит в API (SYSTEM_PROMPT + state_for_prompt, как в chat.py);
  3) правка через update_state доезжает до state_for_prompt (запись → чтение);
  4) в SYSTEM_PROMPT нет устаревшей формулировки про "2-4 предложения";
  5) лог пишется и читается;
  6) бэкапы пишутся.
Ничего не портит: правки в state откатываются в конце.
"""
import sys
import traceback

FAILS = []
OKS = []


def check(name, cond, detail=""):
    if cond:
        OKS.append(name)
        print(f"[ OK ] {name}")
    else:
        FAILS.append(f"{name}: {detail}")
        print(f"[FAIL] {name} {detail}")


def main():
    import otter_state
    from config import SYSTEM_PROMPT

    # 1. state читается
    st = otter_state.read_state()
    check("state читается и не пуст", bool(st.strip()), f"len={len(st)}")

    # 2. состояние доезжает до промпта
    extra = otter_state.state_for_prompt()
    check("state_for_prompt не пуст", bool(extra.strip()))
    check("в промпте есть маркер памяти", "ПАМЯТЬ ПРОШЛЫХ СЕССИЙ" in extra)

    # 3. roundtrip: записал → видно в промпте
    original = st
    marker = "SELFTEST_MARKER_12345"
    try:
        otter_state.update_state("в работе", marker, mode="append")
        check("запись в state видна в промпте",
              marker in otter_state.state_for_prompt())
    finally:
        otter_state.write_state(original)

    # 4. старая формулировка формата ответа не вернулась
    check("в промпте нет '2-4 предложения'",
          "2-4 предложения" not in SYSTEM_PROMPT)
    check("формат ответа актуальный (5-10 предложений)",
          "5-10 предложений" in SYSTEM_PROMPT)

    # 5. лог
    before = otter_state.read_log(tail=1)
    otter_state.log_action("selftest", "health check", "ok", ok=True)
    after = otter_state.read_log(tail=1)
    check("лог пишется и читается",
          "selftest" in after and after != before)

    # 6. бэкапы
    try:
        p = otter_state.BACKUP_DIR
        check("папка бэкапов на месте", p.exists())
    except Exception as e:
        check("папка бэкапов на месте", False, str(e))

    print()
    print(f"Итого: {len(OKS)} зелёных, {len(FAILS)} провалов")
    for f in FAILS:
        print("  -", f)
    return 0 if not FAILS else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
