# 🚀 QUICK START GUIDE

## ⚡ 30 Giây Setup

```bash
# 1. Go to repo
cd Robot_Scara_Parallel_4DOF

# 2. Install dependencies
pip install -r requirements.txt

# 3. Run app
python run.py
```

Done! 🎉

---

## 📂 Repo Structure (Simplified)

```
src/           ← Your code
  ├── gui/     ← Main window (GUI)
  ├── plc/     ← PLC control
  ├── vision/  ← Camera
  └── utils/   ← Helpers

config/        ← Settings (auto-created)
run.py         ← Click here to start! 👈
```

---

## 🎯 Common Commands

| Task | Command |
|------|---------|
| **Run GUI** | `python run.py` |
| **Test Camera** | `python -m src.vision.camera_demo` |
| **Install deps** | `pip install -r requirements.txt` |
| **Learn structure** | Read [STRUCTURE.md](./STRUCTURE.md) |
| **Migrate old code** | See [MIGRATION.md](./MIGRATION.md) |

---

## 📖 Documentation

| File | Use For |
|------|---------|
| [README.md](./README.md) | How to use everything |
| [STRUCTURE.md](./STRUCTURE.md) | Understand the layout |
| [MIGRATION.md](./MIGRATION.md) | What changed from old version |
| [RESTRUCTURE_CHECKLIST.md](./RESTRUCTURE_CHECKLIST.md) | Detailed changes list |

---

## 🔧 PLC Requirements

**Before running, make sure PLC is configured**:

✅ DB not optimized (`Optimized block access = OFF`)
✅ PUT/GET enabled in Security settings
✅ IP address reachable from PC

---

## 💡 Tips

- **Config files** auto-create in `config/` folder
- **Legacy code** stays in `giao_dien/` and `vision/` (can delete after testing)
- **New code** goes in `src/` modules
- **Entry point** is always `python run.py`

---

## ❓ Stuck?

1. Check [STRUCTURE.md](./STRUCTURE.md) for module explanations
2. See [MIGRATION.md](./MIGRATION.md) for old → new file mapping
3. Run `python -c "from src.plc import S7Robot; print('OK')"` to test imports

---

**More info**: Read [README.md](./README.md) 📖

Happy coding! 🚀
