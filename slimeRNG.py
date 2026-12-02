import ctypes
import json
import os
import random
import threading
import time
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

# --- ТАЙМИНГИ ---
PRESS_OFFSETS = [4, 12, 22, 28]  # Секунды внутри 30-сек окна (:15 и :45) для нажатия G
AFK_MIN_SEC = 10                 # Минимальная пауза между шагами (сек)
AFK_MAX_SEC = 15                 # Максимальная пауза между шагами (сек)
STEP_HOLD = 0.12                 # Длительность удержания клавиш движения (сек)
CLICK_DELAY = 0.05               # Задержка кликера ЛКМ (20 кликов/сек)

user32 = ctypes.windll.user32
mouse = Controller()
state_lock = threading.Lock()

# Состояния переключателей
rmb_pressed = False
lmb_clicking = False
afk_active = True
running = True

# Переменные для интерактивного переназначения в консоли
rebind_mode = False
rebind_step = 0
rebind_order = [
    ("toggle_rmb", "Зажать / отпустить ПКМ"),
    ("toggle_lmb", "Вкл / пауза кликера ЛКМ"),
    ("toggle_afk", "Вкл / пауза анти-АФК"),
    ("exit_script", "Безопасный выход из скрипта"),
]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort),
                ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong),
                ("ki", KEYBDINPUT),
                ("padding", ctypes.c_ubyte * 8)]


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


def print_status():
    print("\n=== Текущие горячие клавиши ===")
    print(f"• {format_key_name(HOTKEYS['toggle_rmb']):<8} — зажать / отпустить ПКМ")
    print(f"• {format_key_name(HOTKEYS['toggle_lmb']):<8} — вкл / пауза кликера ЛКМ")
    print(f"• {format_key_name(HOTKEYS['toggle_afk']):<8} — вкл / пауза анти-АФК (сейчас: {'ВКЛ' if afk_active else 'ПАУЗА'})")
    print(f"• {format_key_name(HOTKEYS['exit_script']):<8} — безопасный выход из программы")
    print(f"• {format_key_name(REBIND_TRIGGER_KEY):<8} — переназначить все клавиши прямо здесь\n")


def press_key(scancode: int, hold: float = 0.05):
    extra = ctypes.c_ulong(0)
    inp_down = INPUT(1, KEYBDINPUT(0, scancode, 0x0008, 0, ctypes.pointer(extra)))
    user32.SendInput(1, ctypes.byref(inp_down), ctypes.sizeof(inp_down))
    time.sleep(hold)
    inp_up = INPUT(1, KEYBDINPUT(0, scancode, 0x0008 | 0x0002, 0, ctypes.pointer(extra)))
    user32.SendInput(1, ctypes.byref(inp_up), ctypes.sizeof(inp_up))


def safe_press_boost():
    global lmb_clicking
    with state_lock:
        was_clicking = lmb_clicking
        was_rmb = rmb_pressed

        lmb_clicking = False
        if was_rmb:
            mouse.release(Button.right)

    time.sleep(0.08)
    press_key(GAME_KEYS["collect_boost"], 0.08)
    time.sleep(0.08)

    with state_lock:
        if rmb_pressed and was_rmb:
            mouse.press(Button.right)
        if was_clicking:
            lmb_clicking = True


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
        if lmb_clicking and not rebind_mode:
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


def on_press(key):
    global rmb_pressed, lmb_clicking, afk_active, running, rebind_mode, rebind_step

    # --- РЕЖИМ ПЕРЕНАЗНАЧЕНИЯ КЛАВИШ ---
    if rebind_mode:
        if key == REBIND_TRIGGER_KEY:
            return

        if key == Key.esc:
            rebind_mode = False
            print("\n[ESC] Переназначение отменено. Оставлены прежние клавиши.")
            print_status()
            return

        action_key, action_desc = rebind_order[rebind_step]
        HOTKEYS[action_key] = key
        print(f"  ✔ {action_desc} -> [{format_key_name(key)}]")

        rebind_step += 1
        if rebind_step < len(rebind_order):
            next_desc = rebind_order[rebind_step][1]
            print(f"Нажми новую клавишу для: {next_desc} (или ESC для отмены)...")
        else:
            rebind_mode = False
            save_hotkeys(HOTKEYS)
            print("\n[OK] Все клавиши сохранены в hotkeys.json!")
            print_status()
        return

    # --- ВХОД В РЕЖИМ ПЕРЕНАЗНАЧЕНИЯ (F10) ---
    if key == REBIND_TRIGGER_KEY:
        with state_lock:
            if rmb_pressed:
                mouse.release(Button.right)
                rmb_pressed = False
            lmb_clicking = False

        rebind_mode = True
        rebind_step = 0
        print("\n=== РЕЖИМ НАСТРОЙКИ КЛАВИШ (кликер и ПКМ поставлены на паузу) ===")
