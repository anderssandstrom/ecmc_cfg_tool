"""Conservative structured projection of ordinary ECMC sequence instructions.

Only recognize intact generated If/Else blocks. Arbitrary low-level jumps are
never silently rewritten or hidden. The exact instruction table is authoritative.
"""
from .ecmc_sequence_fields import arg_value


def workflow_blocks(rows):
    """Return nested action/if dictionaries, retaining exact source row indices."""
    by_id = {r["id"]: i for i, r in enumerate(rows)}

    def destination(row, key):
        try:
            return by_id.get(int(arg_value(row, key, "")), -1)
        except (ValueError, TypeError):
            return -1

    def parse(start, stop):
        result = []
        i = start
        while i < stop:
            row = rows[i]
            name = row["Name"]
            if row["Enable"] and row["Action"] == 18 and name.startswith("If "):
                yes = destination(row, "true_step")
                no = destination(row, "false_step")
                skip = no - 1
                if i < yes == i + 1 < skip < no < stop:
                    jump = rows[skip]
                    end = destination(jump, "target")
                    if (jump["Enable"] and jump["Action"] == 19
                            and jump["Name"] == name + " - Skip else"
                            and no < end < stop
                            and rows[end]["Enable"] and rows[end]["Action"] == 0
                            and rows[end]["Name"] == name + " - End"
                            and all(rows[k]["Enable"] for k in (yes,no))):
                        # Incoming references to generated control instructions
                        # or branch bodies from outside the block would make
                        # the structured presentation misleading.
                        outside = False
                        for k, other in enumerate(rows):
                            if i <= k <= end or other["Action"] not in (18,19):
                                continue
                            keys = ("target",) if other["Action"] == 19 else ("true_step","false_step")
                            if any(i < destination(other,key) <= end for key in keys):
                                outside = True
                                break
                        if not outside:
                            result.append(dict(kind="if", index=i, skip=skip, end=end,
                                               then=parse(yes,skip), otherwise=parse(no,end)))
                            i = end + 1
                            continue
            result.append(dict(kind="action", index=i))
            i += 1
        return result
    return parse(0,len(rows))
