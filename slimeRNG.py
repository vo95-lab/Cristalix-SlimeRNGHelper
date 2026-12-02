import ctypes
import json
import os
import random
import subprocess
import sys
import threading
import time
import winsound
from datetime import datetime, timedelta
from pynput.keyboard import Key, KeyCode, Listener
from pynput.mouse import Button, Controller

# --- ПУТЬ К ФАЙЛУ НАСТРОЕК (рядом со скриптом) ---
CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hotkeys.json")

# --- КЛАВИША ВХОДА В РЕЖИМ НАСТРОЙКИ ---
REBIND_TRIGGER_KEY = Key.f10  # Клавиша F10

# --- КЛАВИШИ ПО УМОЛЧАНИЮ ---
DEFAULT_HOTKEYS = {
    "toggle_rmb": Key.f7,     # Зажать / отпустить ПКМ
    "toggle_lmb": Key.f8,     # Вкл / пауза кликера ЛКМ
    "toggle_afk": Key.f9,     # Вкл / пауза анти-АФК
    "exit_script": Key.end,   # Полный выход из скрипта
}

# --- ИГРОВЫЕ КЛАВИШИ (СКАН-КОДЫ WINDOWS: A=0x1E, D=0x20, G=0x22) ---
GAME_KEYS = {
    "move_left": 0x1E,
    "move_right": 0x20,
    "collect_boost": 0x22,
}

# Клавиши, которые нельзя назначать на горячие клавиши (A, D, G в любой раскладке)
RESERVED_CHARS = set("adgфвп")
RESERVED_VKS = {0x41, 0x44, 0x47}

# --- ТАЙМИНГИ ---
PRESS_OFFSETS = [4, 12, 22, 28]  # Секунды внутри 30-сек окна (:15 и :45) для нажатия G
AFK_MIN_SEC = 10                 # Минимальная пауза между шагами (сек)
AFK_MAX_SEC = 15                 # Максимальная пауза между шагами (сек)
STEP_HOLD = 0.12                 # Длительность удержания клавиш движения (сек)
CLICK_DELAY = 0.05               # Задержка кликера ЛКМ (20 кликов/сек)

# --- ЗВУКОВОЕ НАПОМИНАНИЕ О БОССЕ (за минуту до каждого круглого часа, т.е. в XX:59:00) ---
BOSS_REMINDER_ENABLED = True     # Поставь False, чтобы отключить напоминание
BOSS_SOUND_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "boss.wav")
                                 # Если рядом со скриптом лежит boss.wav — проигрывается он (любой мем в формате WAV)
BOSS_USE_VOICE = True            # Иначе голос Windows произнесёт случайную фразу из списка ниже
BOSS_PHRASES = [
    "Босс на подходе! Просыпайся, слайм!",
    "Внимание! Через минуту босс. Не ссы, слайм, гони!",
    "Босс уже близко. Готовь свои слизистые лапки!",
    "Минута до босса. Ну всё, приехали!",
]
BOSS_BEEP_FREQ = 1000            # Запасной вариант (если голос и файл недоступны): частота сигнала (Гц)
BOSS_BEEP_MS = 350               # Длительность одного сигнала (мс)
BOSS_BEEP_COUNT = 3              # Сколько сигналов подряд

user32 = ctypes.windll.user32
mouse = Controller()
state_lock = threading.Lock()

# Состояния переключателей
rmb_pressed = False
lmb_clicking = False
afk_active = True
running = True
boost_pause = False  # True, пока скрипт нажимает клавишу буста (клики и ПКМ временно сняты)

# Зажатые клавиши (защита от автоповтора Windows)
pressed_keys = set()

# Переменные для интерактивного переназначения в консоли
rebind_mode = False
rebind_step = 0
pending_hotkeys = {}  # Новые клавиши собираются здесь и применяются только после 4-го шага
rebind_order = [
    ("toggle_rmb", "Зажать / отпустить ПКМ"),
    ("toggle_lmb", "Вкл / пауза кликера ЛКМ"),
    ("toggle_afk", "Вкл / пауза анти-АФК"),
    ("exit_script", "Безопасный выход из скрипта"),
]


# --- СТРУКТУРЫ ДЛЯ SendInput (корректный размер и для 32-, и для 64-битного Python) ---
class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort),
                ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long),
                ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_ulong),
                ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.c_size_t)]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT),
                ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong),
                ("u", _INPUT_UNION)]


def serialize_key(key_obj) -> str:
    """Преобразует объект клавиши в строку для сохранения в JSON"""
    if isinstance(key_obj, Key):
        return f"Key.{key_obj.name}"
    if isinstance(key_obj, KeyCode):
        if key_obj.char:
            return f"Char.{key_obj.char}"
        if key_obj.vk:
            return f"VK.{key_obj.vk}"
    return str(key_obj)


def deserialize_key(key_str: str):
    """Восстанавливает объект клавиши из строки JSON"""
    if key_str.startswith("Key."):
        name = key_str.split(".", 1)[1]
        return getattr(Key, name, None)
    if key_str.startswith("Char."):
        ch = key_str.split(".", 1)[1]
        return KeyCode.from_char(ch)
    if key_str.startswith("VK."):
        vk = int(key_str.split(".", 1)[1])
        return KeyCode.from_vk(vk)
    return None


def load_hotkeys() -> dict:
    """Загружает настройки из hotkeys.json или создаёт файл по умолчанию"""
    hotkeys = DEFAULT_HOTKEYS.copy()
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            for action, raw_val in data.items():
                parsed = deserialize_key(raw_val)
                if action in hotkeys and parsed is not None:
                    hotkeys[action] = parsed
        except Exception as e:
            print(f"[!] Ошибка чтения настроек ({e}), загружены стандартные.")
    else:
        save_hotkeys(hotkeys)
    return hotkeys


def save_hotkeys(hotkeys: dict):
    """Сохраняет текущие бинды в hotkeys.json"""
    data = {action: serialize_key(k_obj) for action, k_obj in hotkeys.items()}
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


HOTKEYS = load_hotkeys()


def format_key_name(key_obj) -> str:
    if isinstance(key_obj, Key):
        return key_obj.name.upper()
    if isinstance(key_obj, KeyCode):
        if key_obj.char:
            return key_obj.char.upper()
        if key_obj.vk:
            return f"VK_{key_obj.vk}"
    return str(key_obj)


def is_same_key(pressed_key, target_key) -> bool:
    if pressed_key == target_key:
        return True
    if isinstance(pressed_key, KeyCode) and isinstance(target_key, KeyCode):
        if pressed_key.char and target_key.char:
            return pressed_key.char.lower() == target_key.char.lower()
        if pressed_key.vk and target_key.vk:
            return pressed_key.vk == target_key.vk
    return False


def key_id(key_obj) -> str:
    """Стабильный идентификатор клавиши (для учёта зажатых клавиш и поиска дублей)"""
    return serialize_key(key_obj).lower()


def is_reserved_key(key_obj) -> bool:
    """A, D, G — игровые клавиши, их нельзя назначать на горячие клавиши"""
    if isinstance(key_obj, KeyCode):
        if key_obj.char and key_obj.char.lower() in RESERVED_CHARS:
            return True
        if key_obj.vk in RESERVED_VKS:
            return True
    return False


def print_status():
    print("\n=== Текущие горячие клавиши ===")
    print(f"• {format_key_name(HOTKEYS['toggle_rmb']):<8} — зажать / отпустить ПКМ")
    print(f"• {format_key_name(HOTKEYS['toggle_lmb']):<8} — вкл / пауза кликера ЛКМ")
    print(f"• {format_key_name(HOTKEYS['toggle_afk']):<8} — вкл / пауза анти-АФК (сейчас: {'ВКЛ' if afk_active else 'ПАУЗА'})")
    print(f"• {format_key_name(HOTKEYS['exit_script']):<8} — безопасный выход из программы")
    print(f"• {format_key_name(REBIND_TRIGGER_KEY):<8} — переназначить все клавиши прямо здесь\n")


def press_key(scancode: int, hold: float = 0.05):
    inp_down = INPUT(1, _INPUT_UNION(ki=KEYBDINPUT(0, scancode, 0x0008, 0, 0)))
    user32.SendInput(1, ctypes.byref(inp_down), ctypes.sizeof(inp_down))
    time.sleep(hold)
    inp_up = INPUT(1, _INPUT_UNION(ki=KEYBDINPUT(0, scancode, 0x0008 | 0x0002, 0, 0)))
    user32.SendInput(1, ctypes.byref(inp_up), ctypes.sizeof(inp_up))


def safe_press_boost():
    """Нажимает клавишу буста. На это время клики и ПКМ снимаются, но флаги
    пользователя (lmb_clicking, rmb_pressed) не трогаются, поэтому нажатия
    F7/F8 во время буста не теряются."""
    global boost_pause
    with state_lock:
        boost_pause = True
        if rmb_pressed:
            mouse.release(Button.right)

    time.sleep(0.08)
    press_key(GAME_KEYS["collect_boost"], 0.08)
    time.sleep(0.08)

    with state_lock:
        boost_pause = False
        if rmb_pressed:
            mouse.press(Button.right)


def do_afk_wiggle():
    press_key(GAME_KEYS["move_left"], STEP_HOLD)
    time.sleep(0.08)
    press_key(GAME_KEYS["move_right"], STEP_HOLD)


def get_boost_name(dt: datetime) -> str:
    is_even_hour = (dt.hour % 2 == 0)
    if is_even_hour:
        return "Удача" if dt.minute == 15 else "Здоровье"
    else:
        return "Монеты" if dt.minute == 15 else "Урон"


def get_initial_boost_slot(now: datetime) -> datetime:
    candidates = [
        now.replace(minute=15, second=0, microsecond=0),
        now.replace(minute=45, second=0, microsecond=0),
        (now + timedelta(hours=1)).replace(minute=15, second=0, microsecond=0),
    ]
    for slot in candidates:
        if (now - slot).total_seconds() < 28:
            return slot
    return candidates[-1]


def build_boost_schedule(base_time: datetime) -> list[datetime]:
    return [base_time + timedelta(seconds=offset) for offset in PRESS_OFFSETS]


def click_loop():
    while running:
        if lmb_clicking and not rebind_mode and not boost_pause:
            mouse.click(Button.left)
            time.sleep(CLICK_DELAY)
        else:
            time.sleep(0.1)


def farm_loop():
    now = datetime.now()
    base_time = get_initial_boost_slot(now)

    boost_targets = [t for t in build_boost_schedule(base_time) if t > now]
    if not boost_targets:
        base_time += timedelta(minutes=30)
        boost_targets = build_boost_schedule(base_time)

    next_afk_time = now + timedelta(seconds=random.randint(AFK_MIN_SEC, AFK_MAX_SEC))
    print(f"Следующий буст: [{get_boost_name(base_time)}] в {base_time.strftime('%H:%M:%S')}")

    while running:
        now = datetime.now()

        if boost_targets and now >= boost_targets[0]:
            boost_targets.pop(0)
            if not rebind_mode:
                safe_press_boost()
                print(f"[{now.strftime('%H:%M:%S')}] Нажата клавиша буста — [{get_boost_name(base_time)}]")

            if not boost_targets:
                base_time += timedelta(minutes=30)
                boost_targets = build_boost_schedule(base_time)
                print(f"Следующий буст: [{get_boost_name(base_time)}] в {base_time.strftime('%H:%M:%S')}")

        if afk_active and not rebind_mode and now >= next_afk_time:
            do_afk_wiggle()
            delay = random.randint(AFK_MIN_SEC, AFK_MAX_SEC)
            next_afk_time = now + timedelta(seconds=delay)
            print(f"[{now.strftime('%H:%M:%S')}] Анти-АФК: шаг (следующий через {delay} сек)")

        time.sleep(0.1)


def next_boss_reminder(now: datetime) -> datetime:
    """Ближайшее время XX:59:00 строго в будущем"""
    target = now.replace(minute=59, second=0, microsecond=0)
    if target <= now:
        target += timedelta(hours=1)
    return target


def speak_phrase(text: str) -> bool:
    """Произносит фразу голосом Windows (без установки библиотек, через PowerShell)."""
    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "try { $s.SelectVoiceByHints('NotSet','NotSet',0,[System.Globalization.CultureInfo]'ru-RU') } catch {}; "
        "$s.Volume = 100; "
        "$s.Speak($env:BOSS_TEXT)"
    )
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            env={**os.environ, "BOSS_TEXT": text},
            creationflags=0x08000000,  # CREATE_NO_WINDOW
            timeout=30,
            capture_output=True,
        )
        return result.returncode == 0
    except Exception:
        return False


def play_boss_alert():
    """Напоминание: boss.wav -> голосовая фраза -> запасные писки"""
    if os.path.isfile(BOSS_SOUND_FILE):
        try:
            winsound.PlaySound(BOSS_SOUND_FILE, winsound.SND_FILENAME)
            return
        except Exception:
            pass

    if BOSS_USE_VOICE and BOSS_PHRASES:
        phrase = random.choice(BOSS_PHRASES)
        print(f"   🔊 {phrase}")
        if speak_phrase(phrase):
            return

    try:
        for _ in range(BOSS_BEEP_COUNT):
            winsound.Beep(BOSS_BEEP_FREQ, BOSS_BEEP_MS)
            time.sleep(0.15)
    except Exception:
        try:
            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        except Exception:
            pass


def boss_reminder_loop():
    target = next_boss_reminder(datetime.now())
    print(f"Напоминание о боссе: в {target.strftime('%H:%M:%S')}")

    while running:
        now = datetime.now()
        if now >= target:
            # Если компьютер «проспал» время (сон, зависание) — старое напоминание пропускаем
            if (now - target).total_seconds() <= 30:
                boss_time = (target + timedelta(minutes=1)).strftime('%H:%M')
                print(f"[{now.strftime('%H:%M:%S')}] ⏰ Скоро босс! Через минуту, в {boss_time}")
                play_boss_alert()
            target = next_boss_reminder(datetime.now())
        time.sleep(0.2)


def start_rebind_mode():
    """Вход в режим переназначения (F10)"""
    global rmb_pressed, lmb_clicking, rebind_mode, rebind_step, pending_hotkeys
    with state_lock:
        if rmb_pressed:
            if not boost_pause:
                mouse.release(Button.right)
            rmb_pressed = False
        lmb_clicking = False

    pending_hotkeys = {}
    rebind_step = 0
    rebind_mode = True
    print("\n=== РЕЖИМ НАСТРОЙКИ КЛАВИШ (кликер и ПКМ поставлены на паузу) ===")
    print(f"Нажми новую клавишу для: {rebind_order[0][1]} (или ESC для отмены)...")


def handle_rebind_key(key):
    """Обработка нажатия в режиме переназначения"""
    global rebind_mode, rebind_step, pending_hotkeys

    if is_same_key(key, REBIND_TRIGGER_KEY):
        return

    if key == Key.esc:
        rebind_mode = False
        pending_hotkeys = {}
        print("\n[ESC] Переназначение отменено. Оставлены прежние клавиши.")
        print_status()
        return

    if is_reserved_key(key):
        print(f"  ✘ [{format_key_name(key)}] — игровая клавиша (A / D / G), выбери другую.")
        return

    new_id = key_id(key)
    if any(key_id(k) == new_id for k in pending_hotkeys.values()):
        print(f"  ✘ [{format_key_name(key)}] уже выбрана для другого действия, выбери другую.")
        return

    action_key, action_desc = rebind_order[rebind_step]
    pending_hotkeys[action_key] = key
    print(f"  ✔ {action_desc} -> [{format_key_name(key)}]")

    rebind_step += 1
    if rebind_step < len(rebind_order):
        next_desc = rebind_order[rebind_step][1]
        print(f"Нажми новую клавишу для: {next_desc} (или ESC для отмены)...")
    else:
        HOTKEYS.update(pending_hotkeys)
        pending_hotkeys = {}
        rebind_mode = False
        save_hotkeys(HOTKEYS)
        print("\n[OK] Все клавиши сохранены в hotkeys.json!")
        print_status()


def toggle_rmb():
    global rmb_pressed
    with state_lock:
        rmb_pressed = not rmb_pressed
        # Во время нажатия буста физически ПКМ не трогаем: его вернёт safe_press_boost
        if not boost_pause:
            if rmb_pressed:
                mouse.press(Button.right)
            else:
                mouse.release(Button.right)
    print(f"ПКМ: {'ЗАЖАТА' if rmb_pressed else 'отпущена'}")


def toggle_lmb():
    global lmb_clicking
    with state_lock:
        lmb_clicking = not lmb_clicking
    print(f"Кликер ЛКМ: {'ВКЛ' if lmb_clicking else 'ПАУЗА'}")


def toggle_afk():
    global afk_active
    afk_active = not afk_active
    print(f"Анти-АФК: {'ВКЛ' if afk_active else 'ПАУЗА'}")


def shutdown():
    """Безопасная остановка: стоп всех циклов и отпускание ПКМ"""
    global running, rmb_pressed, lmb_clicking
    running = False
    with state_lock:
        lmb_clicking = False
        if rmb_pressed:
            mouse.release(Button.right)
            rmb_pressed = False
    print("\nВыход из скрипта. До встречи!")


def on_press(key):
    # Защита от автоповтора: пока клавиша не отпущена, повторные нажатия игнорируются
    kid = key_id(key)
    if kid in pressed_keys:
        return
    pressed_keys.add(kid)

    if rebind_mode:
        handle_rebind_key(key)
        return

    if is_same_key(key, REBIND_TRIGGER_KEY):
        start_rebind_mode()
        return

    if is_same_key(key, HOTKEYS["toggle_rmb"]):
        toggle_rmb()
    elif is_same_key(key, HOTKEYS["toggle_lmb"]):
        toggle_lmb()
    elif is_same_key(key, HOTKEYS["toggle_afk"]):
        toggle_afk()
    elif is_same_key(key, HOTKEYS["exit_script"]):
        shutdown()
        return False  # останавливает Listener


def on_release(key):
    pressed_keys.discard(key_id(key))


def ignore_injected(msg, data):
    """Отбрасывает нажатия, которые сам скрипт отправляет через SendInput
    (LLKHF_INJECTED = 0x10), чтобы он не реагировал сам на себя."""
    return not (data.flags & 0x10)


WARNING_TEXT = (
    "╔══════════════════════════════════════════════════════════════╗\n"
    "║                        ⚠  ПРЕДУПРЕЖДЕНИЕ                     ║\n"
    "╠══════════════════════════════════════════════════════════════╣\n"
    "║ Кликер и анти-АФК могут нарушать правила Cristalix, а на     ║\n"
    "║ сервере может работать античит. Возможна блокировка          ║\n"
    "║ аккаунта. Ты используешь скрипт на свой страх и риск.        ║\n"
    "╚══════════════════════════════════════════════════════════════╝\n"
)


def main():
    # Проверка звука: python slimeRNG.py --test-sound
    if "--test-sound" in sys.argv:
        print("Проверка звука напоминания о боссе...")
        play_boss_alert()
        print("Готово. Если ничего не услышал — проверь громкость и голоса Windows.")
        return

    print(WARNING_TEXT)
    print("=== Slime RNG: запущен ===")
    print_status()

    threading.Thread(target=click_loop, daemon=True).start()
    threading.Thread(target=farm_loop, daemon=True).start()
    if BOSS_REMINDER_ENABLED:
        threading.Thread(target=boss_reminder_loop, daemon=True).start()

    try:
        with Listener(on_press=on_press,
                      on_release=on_release,
                      win32_event_filter=ignore_injected) as listener:
            listener.join()
    except KeyboardInterrupt:
        shutdown()
    finally:
        if running:
            shutdown()


if __name__ == "__main__":
    main()
