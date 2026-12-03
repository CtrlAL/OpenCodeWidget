# Flicker-Free Status Indicator Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Eliminate card flicker and add an animated circular busy indicator with clear static state icons.

**Architecture:** Keep one persistent `SessionCard` per visible session key and reconcile the card map when rows change. Render status through a small canvas whose arc is animated independently, so a timer tick updates properties rather than rebuilding Tk widgets.

**Tech Stack:** Python 3 standard library, tkinter Canvas, unittest.

---

### Task 1: Pure presentation and reconciliation rules

**Files:**
- Modify: `widget.py`
- Modify: `tests/test_widget.py`

- [ ] **Step 1: Write failing tests**

```python
def test_indicator_visuals_cover_all_states(self):
    self.assertEqual(widget.indicator_visual("busy").symbol, "")
    self.assertEqual(widget.indicator_visual("idle").symbol, "✓")
    self.assertEqual(widget.indicator_visual("permission").symbol, "!")
    self.assertEqual(widget.indicator_visual("retry").symbol, "!")
    self.assertEqual(widget.indicator_visual("error").symbol, "×")

def test_reconcile_keys_reports_reuse_additions_and_removals(self):
    result = widget.reconcile_keys(["a", "b"], ["b", "c"])
    self.assertEqual(result.reused, ("b",))
    self.assertEqual(result.added, ("c",))
    self.assertEqual(result.removed, ("a",))
```

- [ ] **Step 2: Run tests and verify RED**

Run: `python -m unittest discover -s tests -v`

Expected: failures because `indicator_visual` and `reconcile_keys` do not exist.

- [ ] **Step 3: Implement immutable presentation values**

```python
@dataclass(frozen=True)
class IndicatorVisual:
    color: str
    symbol: str
    animated: bool

def indicator_visual(status: str) -> IndicatorVisual:
    symbols = {"idle": "✓", "permission": "!", "retry": "!", "error": "×"}
    return IndicatorVisual(STATUS_COLORS[status], symbols.get(status, ""), status == "busy")
```

Implement `reconcile_keys` as a deterministic comparison that preserves the requested order.

- [ ] **Step 4: Run tests and verify GREEN**

Run: `python -m unittest discover -s tests -v`

Expected: all tests pass.

### Task 2: Persistent session cards

**Files:**
- Modify: `widget.py`

- [ ] **Step 1: Add `StatusIndicator`**

Create one 28×28 Canvas per card. Draw a subdued track and:

```python
canvas.create_arc(5, 5, 23, 23, start=angle, extent=110, width=2, outline=color)
```

for busy state, or a complete ring and centered state symbol for static states.

- [ ] **Step 2: Add `SessionCard`**

The class owns its frame, labels, indicator, event bindings, and `update(row, now)`. `update` changes text, colors, timer, and indicator state without destroying widgets.

- [ ] **Step 3: Reconcile cards in `WidgetApp`**

Maintain:

```python
self.cards: dict[tuple[str, str], SessionCard] = {}
```

Create only added keys, call `pack_forget()` and `destroy()` only for removed keys, use `pack()` in visible order, and call `card.update(...)` for retained keys.

- [ ] **Step 4: Limit animation work**

`_tick()` increments the ring angle and updates existing cards. It must not call `destroy()` and must not rebuild `rows_frame`.

### Task 3: Header icons and verification

**Files:**
- Modify: `widget.py`
- Modify: `README.md`

- [ ] **Step 1: Update header controls**

Use `◈ OpenCode`, `🔔` when sound is active, `🔕` when muted, and `×` for close. Keep accessible text through button names and the existing tooltip-independent layout.

- [ ] **Step 2: Run automated verification**

Run:

```powershell
python -m unittest discover -s tests -v
python -m py_compile widget.py
python -c "import widget; app=widget.WidgetApp(); app.root.after(3000, app.close); app.run(); print('GUI_SMOKE_OK')"
```

Expected: all tests pass, compilation is silent, and the smoke test prints `GUI_SMOKE_OK`.

- [ ] **Step 3: Verify the root cause is absent**

Run:

```powershell
Select-String -Path widget.py -Pattern "child.destroy"
```

Expected: no match in the render/tick path; removal is limited to cards no longer present.
