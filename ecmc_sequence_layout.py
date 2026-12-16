"""Pure layout for safely recognized structured conditionals.

Keep the raw graph for arbitrary control flow. A structured projection is
only used when every branch is a recognized block and no other jumps exist.
"""
from ecmc_sequence_workflow import workflow_blocks
from ecmc_sequence_fields import step_summary, arg_value

WIDTH = 220
GAP = 48
HEIGHT = 52
SPACE = 36


def structured_layout(rows, axes):
    blocks = workflow_blocks(rows)
    hidden = set()
    conditions = set()
    def inspect(items):
        for block in items:
            if block["kind"] == "if":
                conditions.add(block["index"])
                hidden.update((block["skip"], block["end"]))
                inspect(block["then"])
                inspect(block["otherwise"])
    inspect(blocks)
    if not conditions:
        return None
    # No misleading abstraction of arbitrary jumps or disabled instructions.
    if any(not row["Enable"] or (row["Action"] in (16,18,19)
           and i not in conditions and i not in hidden) for i,row in enumerate(rows)):
        return None

    def width(items):
        return max([WIDTH] + [width(b["then"])+GAP+width(b["otherwise"])
                             for b in items if b["kind"]=="if"])
    nodes, links, labels, aliases = [], [], [], {}
    def connect(points, color="next", arrow=True, target=None, key=None):
        links.append(dict(points=points, color=color, arrow=arrow, target=target, key=key))
    def chain(items, center, top):
        first = None
        previous = None
        for block in items:
            i = block["index"]
            row = rows[i]
            slot = row["id"]
            entry = (center,top)
            if first is None:
                first = entry
            if previous is not None:
                connect([previous,entry],target=slot)
            if block["kind"] == "if":
                condition = f"{arg_value(row,'item','Choose data item')} {arg_value(row,'op','eq')} {arg_value(row,'value','0')}"
                nodes.append(dict(slot=slot,x=center-WIDTH/2,y=top,w=WIDTH,h=HEIGHT+12,
                                  title="IF", detail=condition, action=18))
                lw,rw = width(block["then"]),width(block["otherwise"])
                left = center-(rw+GAP)/2
                right = center+(lw+GAP)/2
                fork = top+HEIGHT+12+SPACE/2
                branch_top = fork+SPACE
                yes_entry,yes_exit = chain(block["then"],left,branch_top)
                no_entry,no_exit = chain(block["otherwise"],right,branch_top)
                yes_slot = rows[block["then"][0]["index"]]["id"]
                no_slot = rows[block["otherwise"][0]["index"]]["id"]
                for dest, color, name, target in ((yes_entry,"true","True",yes_slot),(no_entry,"false","False",no_slot)):
                    connect([(center,top+HEIGHT+12),(center,fork),(dest[0],fork),dest],color,target=target,key=(slot,target))
                    labels.append((dest[0],fork+5,name,color))
                merge = max(yes_exit[1],no_exit[1])+SPACE
                connect([yes_exit,(left,merge),(center,merge)],"true",False)
                connect([no_exit,(right,merge),(center,merge)],"false",False)
                # Internal skip/end slots are mapped to the visible branch
                # condition for live selection, never inferred as executed actions.
                aliases[rows[block["skip"]]["id"]] = slot
                aliases[rows[block["end"]]["id"]] = slot
                previous = (center,merge)
                top = merge+SPACE
            else:
                name = row["Name"]
                detail = step_summary(row,axes)
                if name.endswith((" - Then"," - Else")):
                    name = ""
                    if row["Action"] == 0:
                        detail = "Choose action…"
                nodes.append(dict(slot=slot,x=center-WIDTH/2,y=top,w=WIDTH,h=HEIGHT,
                                  title=name or detail,detail=detail if name else "",action=row["Action"]))
                previous = (center,top+HEIGHT)
                top += HEIGHT+SPACE
        return first,previous
    _,last = chain(blocks,0,20)
    done = (0,last[1]+SPACE)
    connect([last,done])
    return dict(nodes=nodes,links=links,labels=labels,aliases=aliases,done=done)
