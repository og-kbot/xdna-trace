# Input-freeze runbook (keyboard/trackpad/trackpoint dead, USB alive)

Observed incident (2026-12-12 17:15-17:46): internal keyboard (i8042 PS/2
serio0), TrackPoint (i8042 serio1) and touchpad (ELAN0688, I2C via
AMDI0010:01) all stopped responding simultaneously; USB mouse (YICHIP
receiver, separate PCIe device) kept working. Kernel stayed healthy the
whole time (journal logging normally; no OOM, no hung tasks, no psmouse
errors). Session recovered only by reboot.

Symptom signature: compositor ALIVE (USB mouse works). Key repeat ("S"
stuck) is software repeat in the compositor — the key-up event never
arrived because the input path died between down and up.

## Literature (symptom matches)

- Arch forum #309725: ThinkPad P16s Gen 4 AMD, same BIOS family
  (R2XET, they had 1.15/EC 1.08; ours 1.23/EC R2XHT34W), keyboard
  lockup "not even ctrl+alt+F3 works", EC suspected, UNRESOLVED —
  i8042 params / thinkpad_acpi blacklist / fwupd all no-ops.
- AskUbuntu #1430079: keyboard+touchpad die together, USB mouse fine,
  random onset; suspend/resume restored function.
- unix.SE #798083 (T14 Gen1): PS/2 input dies mid-use; recovery
  WITHOUT reboot: `modprobe -r psmouse && modprobe psmouse`.
- bazzite #5260 (Legion Go 2, AMD): EC/UCSI comms timeouts -> freezes,
  traced to EC firmware, kernel-arg mitigation.
- Our own boot logs, Dec 4: 74x ACPI AE_AML_LOOP_TIMEOUT in
  \_SB.PCI0.LPC0.EC0.HKEY.* — the embedded controller's AML methods
  timing out. EC sits next to the keyboard controller and drives the
  keyboard-inhibit signal (i8042 "Keylock active" at boot).

## Working hypothesis

EC / ACPI-AML wedge: one event inhibits the PS/2 keyboard and stalls
the ACPI-managed I2C host controller while USB (independent) lives on.

## Next freeze — recovery to TRY BEFORE rebooting (SSH in from phone or USB-mouse-driven terminal)

1. Confirm session alive: `swaymsg -t get_version` (or USB mouse moves).
2. `sudo modprobe -r psmouse && sleep 2 && sudo modprobe psmouse`
3. If touchpad still dead: reload the I2C host:
   `sudo modprobe -r i2c_designware_platform && sudo modprobe i2c_designware_platform`
   (or unbind/rebind AMDI0010:01 driver).
4. If still dead, try suspend/resume (lid or `systemctl suspend`) —
   restored function for the AskUbuntu reporter.
5. Check `dmesg | tail -30` for atkbd/psmouse/ACPI errors appearing.
6. If all recovery fails: power off via USB mouse, then read
   /var/log/freeze-forensics/<ts>/ — freeze-watch snapshots IRQ
   counters for i8042 (irq 1/12): static counters across successive
   snapshots = PS/2 interrupts provably not firing.

## Telemetry in place

- freeze-watch.service (system): always-on amdxdna tracepoint ring +
  stall detection; snapshots journal/dmesg/trace/PSI/IRQs to
  /var/log/freeze-forensics/ every 30s while stalled.
- session-heartbeat.service (user): exercises sway IPC every 3s.
- NPU left fully enabled throughout; if the NPU is implicated despite
  the clean logs, the trace ring will show it at the freeze.
