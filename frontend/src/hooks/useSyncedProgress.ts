import { useCallback, useState } from "react";

export function findNearestGridIndex(sGrid: number[], targetS: number | null): number | null {
  if (targetS === null || sGrid.length === 0) return null;
  let lo = 0;
  let hi = sGrid.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (sGrid[mid] < targetS) lo = mid + 1;
    else hi = mid;
  }
  if (lo > 0 && Math.abs(sGrid[lo - 1] - targetS) <= Math.abs(sGrid[lo] - targetS)) {
    return lo - 1;
  }
  return lo;
}

export function useSyncedProgress() {
  const [hoveredS, setHoveredS] = useState<number | null>(null);
  const [selectedSegmentId, setSelectedSegmentId] = useState<string | null>(null);

  const toggleSegment = useCallback((segmentId: string) => {
    setSelectedSegmentId((prev) => (prev === segmentId ? null : segmentId));
  }, []);

  return {
    hoveredS,
    setHoveredS,
    selectedSegmentId,
    setSelectedSegmentId,
    toggleSegment,
  };
}
