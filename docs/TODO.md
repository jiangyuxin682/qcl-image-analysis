# Next steps

[Project status](PROJECT_STATUS.md) · [Decision history](DESIGN_DECISIONS.md)

These are suggested priorities. Update the order when the user sets a new direction.

## Resume annotation

- [ ] Locate the latest HeLa 050 Ground Truth save. Preserve the starting archive and document any newer progress.
- [ ] Review F1, build provisional trajectories and reopen a saved copy to verify that IDs and uncertainty flags persist.
- [ ] Review ambiguous identities, boundary contacts and divisions. Record the reviewed frame range and unresolved cases.

## Validate the approach

- [ ] Compare primary segmentation and selected SAM 3.1 corrections on independently reviewed examples. Report overlap, missed instances, neighbor conflicts and review time.
- [ ] Measure identity switches and division errors on verified tracks before interpreting single-cell signal trends.

## Reproducibility

- [ ] Verify a clean Python 3.12 setup using the [installation guide](../ui/INSTALLATION.md). Check the GUI and Windows build separately.
- [ ] Inventory large local research artifacts separately so another workstation can locate them.
