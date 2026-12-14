// Shared by Dashboard and History. Null markers are display-only, never samples.
function historySeries(history, field, divisor = 1) {
    const values = [];
    let previous = null;
    for (const point of history.points) {
        if (previous !== null &&
            point.first_sample_at - previous.last_sample_at > history.gap_threshold_seconds) {
            values.push({x: (previous.timestamp + point.timestamp) / 2,
                         y: null, minimum: null, maximum: null});
        }
        const value = point[field];
        values.push({x: point.timestamp,
                     y: Number.isFinite(value) ? value / divisor : null,
                     minimum: point[field + "_min"] ?? null,
                     maximum: point[field + "_max"] ?? null});
        previous = point;
    }
    return values;
}
