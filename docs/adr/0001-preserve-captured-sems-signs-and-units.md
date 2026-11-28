# Preserve Captured SEMS Signs and Units

SEMS responses use field-specific signs and units that vary across station,
device, and endpoint contracts. Preserve those conventions and convert a value
only when a sanitized capture establishes the target unit or sign; do not use
generic absolute-value, import/export reversal, or battery-flow normalization.
