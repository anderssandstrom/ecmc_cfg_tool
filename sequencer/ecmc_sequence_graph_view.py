"""Qt control-flow view; no IOC writes or independent configuration."""
import math
from qt_compat import QtCore, QtGui, QtWidgets
from .ecmc_sequence_fields import step_summary, arg_value, named_target
from .ecmc_sequence_graph import flow_edges
from .ecmc_sequence_layout import structured_layout


class FlowNode(QtWidgets.QGraphicsRectItem):
    def __init__(self, rect, slot, callback):
        super().__init__(rect)
        self.slot, self.callback = slot, callback
        self.setCursor(QtCore.Qt.PointingHandCursor)

    def mousePressEvent(self, event):
        self.callback(self.slot)
        event.accept()


class FlowEdge(QtWidgets.QGraphicsPathItem):
    def __init__(self, path, target, callback):
        super().__init__(path)
        self.target, self.callback = target, callback
        if target is not None:
            self.setCursor(QtCore.Qt.PointingHandCursor)

    def mousePressEvent(self, event):
        if self.target is not None:
            self.callback(self.target)
        event.accept()


class SequenceGraph(QtWidgets.QGraphicsView):
    def __init__(self, select, owner=None):
        super().__init__()
        self.select = select
        self.owner = owner
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.drop_points = []
        self._drop_markers = []
        self._press = None
        self._drag_slot = None
        self.setScene(QtWidgets.QGraphicsScene(self))
        self.setRenderHint(QtGui.QPainter.Antialiasing)
        self._key = None
        self.nodes = {}
        self.edges = {}
        self.active = None
        self.error = False
        self.observed = None
        self.aliases = {}

    def set_steps(self, rows, axes, selected):
        key = (repr(rows), repr(axes))
        if key != self._key:
            self._key = key
            self.active = None
            self.observed = None
            self._draw(rows, axes)
        self.set_selected(selected)

    def _draw(self, rows, axes):
        layout = structured_layout(rows, axes)
        self.aliases = {}
        self.drop_points = []
        self._drop_markers = []
        if layout is not None:
            self._draw_structured(layout)
            return
        scene = self.scene()
        scene.clear()
        self.nodes, self.edges = {}, {}
        text_color = self.palette().color(QtGui.QPalette.Text)
        base = self.palette().color(QtGui.QPalette.Base)
        x, w, h, stride = 190, 260, 68, 108
        positions = {row["id"]: 20 + i * stride for i, row in enumerate(rows)}
        end_y = 20 + len(rows) * stride
        positions[None] = end_y
        def text(value, px, py, color=text_color, parent=None):
            item = QtWidgets.QGraphicsSimpleTextItem(str(value), parent)
            if parent is None:
                scene.addItem(item)
            item.setBrush(QtGui.QBrush(color))
            item.setPos(px, py)
            item.setAcceptedMouseButtons(QtCore.Qt.NoButton)
            return item

        # Allocate separate lanes for nonlocal connections, including loops.
        connections = flow_edges(rows)
        lanes = {"left": [], "right": []}
        for src, dst, label, valid in connections:
            sy = positions[src] + h / 2
            dy = positions.get(dst, positions[src]) + h / 2
            color = QtGui.QColor("#bc5656" if not valid else
                                 "#27875c" if label.startswith("True") else
                                 "#b16c39" if label == "False" else
                                 "#527ec0" if label == "Goto" else "#82909c")
            path = QtGui.QPainterPath()
            local = valid and not label and dst in positions and positions[dst] > positions[src]
            if local and positions[dst] - positions[src] == stride:
                path.moveTo(x+w/2, positions[src]+h)
                path.lineTo(x+w/2, positions[dst])
                tip = (x+w/2, positions[dst])
                previous = (x+w/2, positions[src]+h)
            else:
                left = label.startswith("True")
                side = "left" if left else "right"
                intervals = lanes[side]
                lo, hi = sorted((sy, dy))
                hi += 12
                lane = next((i for i, used in enumerate(intervals)
                             if all(hi < a or lo > b for a,b in used)), len(intervals))
                if lane == len(intervals):
                    intervals.append([])
                intervals[lane].append((lo,hi))
                edge_x = x if left else x+w
                outer = edge_x + (-1 if left else 1) * (32+lane*24)
                path.moveTo(edge_x, sy)
                path.lineTo(outer, sy)
                if valid:
                    # Self loops have a visible return leg.
                    arrival = dy - 16 if src == dst else dy
                    path.lineTo(outer, arrival)
                    path.lineTo(edge_x, arrival)
                    tip, previous = (edge_x, arrival), (outer, arrival)
                else:
                    tip, previous = (outer, sy), (edge_x, sy)
                caption = label or "Next"
                if not valid:
                    caption += f" → {dst} (invalid)"
                text(caption, min(edge_x,outer)+3, sy-20, color)
            edge = FlowEdge(path, dst if valid else None, self.select)
            edge.setPen(QtGui.QPen(color, 2))
            edge.setZValue(-2)
            scene.addItem(edge)
            self.edges.setdefault((src,dst), []).append((edge,color,valid))
            angle = math.atan2(tip[1]-previous[1], tip[0]-previous[0])
            polygon = QtGui.QPolygonF([QtCore.QPointF(*tip),
                QtCore.QPointF(tip[0]-9*math.cos(angle-.45), tip[1]-9*math.sin(angle-.45)),
                QtCore.QPointF(tip[0]-9*math.cos(angle+.45), tip[1]-9*math.sin(angle+.45))])
            arrow = scene.addPolygon(polygon, QtGui.QPen(color), QtGui.QBrush(color))
            arrow.setZValue(-1)
            arrow.setAcceptedMouseButtons(QtCore.Qt.NoButton)
        for row in rows:
            slot, action = row["id"], row["Action"]
            rect = QtCore.QRectF(x, positions[slot], w, h)
            node = FlowNode(rect, slot, self.select)
            scene.addItem(node)
            self.nodes[slot] = (node, bool(row["Enable"]), action)
            detail = step_summary(row, axes)
            if action == 19:
                detail = 'Goto ' + named_target(rows, arg_value(row, 'target'), axes)
            if action in (16,18):
                detail = f"{arg_value(row,'item')} {arg_value(row,'op','eq')} {arg_value(row,'value','0')}"
            font = QtGui.QFontMetrics(self.font())
            text(f"{slot:03d} · " + ("Branch" if action == 18 else "Exit condition" if action == 16 else "Step"), x+10, positions[slot]+5, parent=node)
            text(font.elidedText(detail, QtCore.Qt.ElideRight, w-20), x+10, positions[slot]+25, parent=node)
            text(font.elidedText(row["Name"] if row["Enable"] else "Disabled — skipped", QtCore.Qt.ElideRight, w-20), x+10, positions[slot]+45, parent=node)
            node.setToolTip(detail)
        done = scene.addRect(x+75,end_y,110,32,QtGui.QPen(text_color),QtGui.QBrush(base))
        text("Completion",x+88,end_y+6)
        self.drop_points = [(x+w/2,20+i*stride-18,i) for i in range(len(rows)+1)]
        self._make_drop_markers()
        scene.setSceneRect(scene.itemsBoundingRect().adjusted(-25,-20,25,20))

    def _draw_structured(self, layout):
        scene = self.scene()
        scene.clear()
        self.nodes, self.edges = {}, {}
        self.aliases = layout["aliases"]
        text_color = self.palette().color(QtGui.QPalette.Text)
        base = self.palette().color(QtGui.QPalette.Base)
        colors = {"true": "#27875c", "false": "#b16c39", "next": "#82909c", "goto": "#527ec0", "invalid": "#bc5656"}

        def text(value, x, y, color=text_color, parent=None, center=False):
            item = QtWidgets.QGraphicsSimpleTextItem(str(value),parent)
            if parent is None:
                scene.addItem(item)
            item.setBrush(QtGui.QBrush(color))
            item.setPos(x-item.boundingRect().width()/2 if center else x,y)
            item.setAcceptedMouseButtons(QtCore.Qt.NoButton)
            return item

        for link in layout["links"]:
            points = link["points"]
            color = QtGui.QColor(colors[link["color"]])
            path = QtGui.QPainterPath(QtCore.QPointF(*points[0]))
            for p in points[1:]:
                path.lineTo(*p)
            edge = FlowEdge(path,link["target"],self.select)
            edge.setPen(QtGui.QPen(color,2))
            edge.setZValue(-2)
            scene.addItem(edge)
            if link["key"] is not None:
                self.edges.setdefault(link["key"],[]).append((edge,color,True))
            if link["arrow"]:
                tip,prev = points[-1],points[-2]
                angle = math.atan2(tip[1]-prev[1],tip[0]-prev[0])
                polygon = QtGui.QPolygonF([QtCore.QPointF(*tip),
                    QtCore.QPointF(tip[0]-8*math.cos(angle-.45),tip[1]-8*math.sin(angle-.45)),
                    QtCore.QPointF(tip[0]-8*math.cos(angle+.45),tip[1]-8*math.sin(angle+.45))])
                arrow = scene.addPolygon(polygon,QtGui.QPen(color),QtGui.QBrush(color))
                arrow.setZValue(-1)
                arrow.setAcceptedMouseButtons(QtCore.Qt.NoButton)
        for x,y,label,color in layout["labels"]:
            text(label,x,y,QtGui.QColor(colors[color]),center=True)
        metrics = QtGui.QFontMetrics(self.font())
        for spec in layout["nodes"]:
            slot,x,y,w,h = (spec[k] for k in ("slot","x","y","w","h"))
            node = FlowNode(QtCore.QRectF(x,y,w,h),slot,self.select)
            scene.addItem(node)
            self.nodes[slot] = (node,spec.get("enabled",True),spec["action"])
            title = metrics.elidedText(spec["title"],QtCore.Qt.ElideRight,int(w-16))
            detail = metrics.elidedText(spec["detail"],QtCore.Qt.ElideRight,int(w-16))
            text(title,x+w/2,y+(8 if detail else 17),parent=node,center=True)
            if detail:
                text(detail,x+w/2,y+30,parent=node,center=True)
            node.setToolTip(spec["title"]+"\n"+spec["detail"])
        x,y = layout["done"]
        scene.addRect(x-55,y,110,30,QtGui.QPen(text_color),QtGui.QBrush(base))
        text("Completion",x,y+6,center=True)
        self.drop_points = layout['drops']
        self._make_drop_markers()
        scene.setSceneRect(scene.itemsBoundingRect().adjusted(-24,-20,24,20))

    def _make_drop_markers(self):
        for x,y,index in self.drop_points:
            item = self.scene().addEllipse(x-7,y-7,14,14,
                QtGui.QPen(QtGui.QColor("#5289cf"),2),
                QtGui.QBrush(QtGui.QColor("#dbeafe")))
            item.setZValue(10)
            item.setAcceptedMouseButtons(QtCore.Qt.NoButton)
            item.hide()
            self._drop_markers.append(item)

    def _drag_position(self,event):
        return self.mapToScene(event.position().toPoint() if hasattr(event,"position") else event.pos())

    def _source_slot(self,event):
        if self.owner is None:
            return None
        if event.source() is self.owner.library:
            action = self.owner.library_action()
            return ("library", action) if action is not None else None
        if event.source() is self and self._drag_slot is not None:
            return ("flow", self._drag_slot)
        return None

    def _candidate(self,event):
        source = self._source_slot(event)
        if source is None or not self.owner._editing_ready():
            return None
        pos = self._drag_position(event)
        choices = [(math.hypot(pos.x()-x,pos.y()-y),i,index)
                   for i,(x,y,index) in enumerate(self.drop_points)
                   if self.owner.can_flow_drop(source,index)]
        if not choices:
            return None
        distance,i,index = min(choices)
        return (i,index) if distance <= 38 else None

    def _show_markers(self,event=None):
        source = self._source_slot(event) if event is not None else None
        candidate = self._candidate(event) if source is not None else None
        for i,marker in enumerate(self._drop_markers):
            allowed = source is not None and self.owner.can_flow_drop(source,self.drop_points[i][2])
            marker.setVisible(allowed)
            marker.setBrush(QtGui.QBrush(QtGui.QColor("#5289cf" if candidate and candidate[0]==i else "#dbeafe")))

    def dragEnterEvent(self,event):
        if self._source_slot(event) is not None and self.owner._editing_ready():
            event.acceptProposedAction()
            self._show_markers(event)
        else:
            event.ignore()

    def dragMoveEvent(self,event):
        self._show_markers(event)
        if self._candidate(event) is not None:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self,event):
        self._show_markers()
        event.accept()

    def dropEvent(self,event):
        candidate = self._candidate(event)
        source = self._source_slot(event)
        self._show_markers()
        if candidate is not None and self.owner.flow_drop(source,candidate[1]):
            # Copy action prevents QListWidget from removing library entries.
            event.setDropAction(QtCore.Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def mousePressEvent(self,event):
        self._press = event.pos()
        self._drag_slot = None
        item = self.itemAt(event.pos())
        while item is not None and not isinstance(item,FlowNode):
            item = item.parentItem()
        if isinstance(item,FlowNode) and event.button()==QtCore.Qt.LeftButton:
            self._drag_slot = item.slot
        super().mousePressEvent(event)

    def mouseMoveEvent(self,event):
        if (self.owner is not None and self._drag_slot is not None and self._press is not None
                and event.buttons() & QtCore.Qt.LeftButton
                and (event.pos()-self._press).manhattanLength() >= QtWidgets.QApplication.startDragDistance()):
            if not self.owner.can_drag_flow_slot(self._drag_slot):
                return
            drag = QtGui.QDrag(self)
            mime = QtCore.QMimeData()
            mime.setText("ECMC sequence action")
            drag.setMimeData(mime)
            if hasattr(drag,"exec_"):
                drag.exec_(QtCore.Qt.CopyAction)
            else:
                drag.exec(QtCore.Qt.CopyAction)
            self._drag_slot = None
            self._press = None
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self,event):
        self._press = None
        self._drag_slot = None
        super().mouseReleaseEvent(event)

    def set_selected(self, slot):
        self.selected = self.aliases.get(slot,slot)
        self._style()

    def set_execution(self, slot, error=False, follow=False):
        if slot is None:
            self.observed = None
        elif self.active is not None and self.active != slot:
            # Samples can skip steps. Never infer an unobserved path.
            self.observed = (self.active, slot) if len(self.edges.get((self.active,slot), ())) == 1 else None
        changed = slot != self.active
        self.active, self.error = slot, error
        self._style()
        if changed and follow and slot in self.nodes and self.isVisible():
            self.ensureVisible(self.nodes[slot][0])

    def _style(self):
        base = self.palette().color(QtGui.QPalette.Base)
        for slot,(node,enabled,action) in self.nodes.items():
            color = QtGui.QColor("#888888" if not enabled else "#bd933d" if action in (16,18) else "#8593a4")
            fill = base
            if slot == self.active:
                fill = QtGui.QColor("#f3b1b1" if self.error else "#b5ebbd")
            if slot == getattr(self,"selected",None):
                color = QtGui.QColor("#5289cf")
            node.setPen(QtGui.QPen(color, 3 if slot == getattr(self,"selected",None) else 1.5))
            node.setBrush(QtGui.QBrush(fill))
            node.setOpacity(1 if enabled else .55)
        for key, items in self.edges.items():
            for edge,color,valid in items:
                edge.setPen(QtGui.QPen(QtGui.QColor("#24975b") if valid and key == self.observed else color,
                                      4 if valid and key == self.observed else 2))
