using System;

namespace OniBridge
{
    // Missing, occupied, hot, wet and potentially unstable cells are all unsafe.
    internal enum BedCell { Unsafe, Oxygen, Ground, Sandstone }

    internal static class BedClearance
    {
        private static bool Floor(BedCell cell)
        {
            return cell == BedCell.Ground || cell == BedCell.Sandstone;
        }

        public static bool Fits(Func<int, int, BedCell> at)
        {
            if (at(0, 0) != BedCell.Sandstone || at(0, 1) != BedCell.Oxygen ||
                !Floor(at(0, -1))) return false;
            bool openSide = false;
            for (int x = -1; x <= 1; x += 2)
            {
                BedCell bottom = at(x, -1), side = at(x, 0), head = at(x, 1);
                if (bottom == BedCell.Unsafe || side == BedCell.Unsafe || head == BedCell.Unsafe)
                    return false;
                if (Floor(bottom) && side == BedCell.Oxygen && head == BedCell.Oxygen)
                    openSide = true;
            }
            return openSide;
        }
    }
}
