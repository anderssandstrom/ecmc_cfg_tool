"""Pure layout for safely recognized structured conditionals.

Keep the raw graph for arbitrary control flow. A structured projection is
only used when every branch is a recognized block and no other jumps exist.
"""
from .ecmc_sequence_workflow import workflow_blocks
from .ecmc_sequence_fields import step_summary, arg_value, named_target
from .ecmc_sequence_graph import flow_edges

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
    # A raw jump elsewhere must not destroy the structured layout. Only
    # collapse blocks whose bodies have ordinary fallthrough or nested
    # recognized conditionals; otherwise retain the exact raw graph.
    def safe(items, inside=False):
        for block in items:
            row = rows[block["index"]]
            if block["kind"] == "if":
                if not safe(block["then"], True) or not safe(block["otherwise"], True):
                    return False
            elif inside and (not row["Enable"] or row["Action"] in (18,19)):
                return False
        return True
    if not safe(blocks):
        return None

    def width(items):
        return max([WIDTH] + [width(b["then"])+GAP+width(b["otherwise"])
                             for b in items if b["kind"]=="if"])
    nodes, links, labels, aliases, drops = [], [], [], {}, []
    def connect(points, color="next", arrow=True, target=None, key=None):
        links.append(dict(points=points, color=color, arrow=arrow, target=target, key=key))
    def chain(items, center, top):
        first = None
        previous = None
        previous_slot = None
        for block in items:
            i = block["index"]
            row = rows[i]
            slot = row["id"]
            entry = (center,top)
            # Before the first branch action is intentionally excluded: the
            # conditional targets its existing first instruction by identity.
            if previous is not None or items is blocks:
                drops.append((center,top-SPACE/2,i))
            if first is None:
                first = entry
            if previous is not None and row["Enable"]:
                # Disabled nodes occupy space but never receive a normal edge.
                if entry[1]-previous[1] > SPACE*2:
                    side = center-WIDTH/2-18
                    connect([previous,(previous[0],previous[1]+12),
                             (side,previous[1]+12),(side,entry[1]-12),
                             (center,entry[1]-12),entry],target=slot)
                else:
                    connect([previous,entry], "false" if previous_slot is not None and next((r["Action"] for r in rows if r["id"]==previous_slot),-1)==16 else "next",target=slot)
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
                drops.extend([(left,yes_exit[1]+SPACE/2,block['skip']),
                              (right,no_exit[1]+SPACE/2,block['end'])])
                merge = max(yes_exit[1],no_exit[1])+SPACE
                connect([yes_exit,(left,merge),(center,merge)],"true",False)
                connect([no_exit,(right,merge),(center,merge)],"false",False)
                # Internal skip/end slots are mapped to the visible branch
                # condition for live selection, never inferred as executed actions.
                aliases[rows[block["skip"]]["id"]] = slot
                aliases[rows[block["end"]]["id"]] = slot
                previous = (center,merge)
                previous_slot = rows[block["end"]]["id"]
                top = merge+SPACE
            else:
                name = row["Name"]
                detail = step_summary(row,axes)
                if name.endswith((" - Then"," - Else")):
                    name = ""
                    if row["Action"] == 0:
                        detail = "Choose action…"
                if row["Action"] == 19:
                    detail = "Goto " + named_target(rows,arg_value(row,"target"),axes)
                if row["Action"] in (16,18):
                    detail = f"{arg_value(row,'item','Choose data item')} {arg_value(row,'op','eq')} {arg_value(row,'value','0')}"
                nodes.append(dict(slot=slot,x=center-WIDTH/2,y=top,w=WIDTH,h=HEIGHT,
                                  title=name or detail,detail=detail if name else "",action=row["Action"],
                                  enabled=bool(row["Enable"])))
                if row["Enable"]:
                    previous = None if row["Action"] in (18,19) else (center,top+HEIGHT)
                    previous_slot = slot
                top += HEIGHT+SPACE
        return first,previous
    _,last = chain(blocks,0,20)
    done = (0,max([n["y"]+n["h"] for n in nodes]+[last[1] if last else 0])+SPACE)
    if last is not None:
        if done[1]-last[1] > SPACE*2:
            side = -WIDTH/2-18
            connect([last,(last[0],last[1]+12),(side,last[1]+12),
                     (side,done[1]-12),(0,done[1]-12),done])
        else:
            connect([last,done])
    # Explicit low-level jumps outside the recognized blocks retain their
    # actual destinations, including loops, exits and invalid targets.
    by_slot = {n["slot"]:n for n in nodes}
    raw = {row["id"] for i,row in enumerate(rows)
           if row["Enable"] and row["Action"] in (16,18,19)
           and i not in conditions and i not in hidden}
    outer = max(n["x"]+n["w"] for n in nodes)+32
    for lane,(src,dst,label,valid) in enumerate(e for e in flow_edges(rows) if e[0] in raw and not (e[2]=="False" and by_slot[e[0]]["action"]==16)):
        # Exit false follows the local chain, including its hidden merge.
        # Only its true/exit edge needs separate routing.
        node = by_slot[src]
        start = (node["x"]+node["w"],node["y"]+node["h"]/2)
        x = outer+lane*25
        color = "invalid" if not valid else "true" if label.startswith("True") else "false" if label=="False" else "goto"
        points = [start,(x,start[1])]
        if valid:
            if dst is None:
                finish = (55,done[1]+15)
            else:
                dest = by_slot.get(dst)
                if dest is None:
                    return None  # Never guess a hidden destination.
                finish = (dest["x"]+dest["w"],dest["y"]+dest["h"]/2)
                if dst == src:
                    finish = (finish[0],finish[1]-12)
            points.extend([(x,finish[1]),finish])
        connect(points,color,target=dst if valid else None,key=(src,dst) if valid else None)
        labels.append((x,start[1]-18,label if valid else f"{label} → {dst} (invalid)",color))
    drops.append((0,done[1]-SPACE/2,len(rows)))
    return dict(nodes=nodes,links=links,labels=labels,aliases=aliases,done=done,drops=drops)
