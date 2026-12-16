"""Compact responsive card grid, shared by hardware and multi-axis panels."""
def column_count(width, count, preferred, gap=6):
    if count<=0:
        return 1
    return max(1,min(count,(max(0,width)+gap)//(max(1,preferred)+gap)))

from qt_compat import QtCore, QtWidgets

class BoundedTabWidget(QtWidgets.QTabWidget):
    """Keep hidden pages and accumulated tab labels from widening the workspace."""
    def minimumSizeHint(self):
        return QtCore.QSize(0,0)

    def sizeHint(self):
        return QtCore.QSize(640,480)

def visible_width(widget):
    """Use the visible intersection with ancestors, not an oversized content widget."""
    left=widget.mapToGlobal(QtCore.QPoint(0,0)).x()
    right=left+widget.width()
    parent=widget.parentWidget()
    while parent is not None:
        x=parent.mapToGlobal(QtCore.QPoint(0,0)).x()
        left=max(left,x)
        right=min(right,x+parent.width())
        parent=parent.parentWidget()
    return max(0,right-left)


def configure_compact_signal_table(table):
    """Keep signal controls readable while leaving vertical space for plots."""
    font = table.font()
    if font.pointSizeF() > 0:
        font.setPointSizeF(max(9., font.pointSizeF() - 1.))
    elif font.pixelSize() > 0:
        font.setPixelSize(max(12, font.pixelSize() - 1))
    table.setFont(font)
    table.horizontalHeader().setFont(font)
    table.verticalHeader().setFont(font)
    header = table.verticalHeader()
    header.setSectionResizeMode(QtWidgets.QHeaderView.Fixed)
    row_height = max(22, table.fontMetrics().height() + 6)
    header.setMinimumSectionSize(row_height)
    header.setDefaultSectionSize(row_height)
    table.horizontalHeader().setFixedHeight(max(20, table.fontMetrics().height() + 5))
    table.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
    table.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
    table.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)


def compact_signal_axis_selector(combo, table):
    combo.setFont(table.font())
    combo.setMinimumHeight(0)
    combo.setMaximumHeight(table.verticalHeader().defaultSectionSize())


def resize_compact_signal_table(table, visible_rows=3):
    """Cap the table at three rows; additional signals remain scrollable."""
    height = table.horizontalHeader().height()
    height += sum(table.rowHeight(i) for i in range(min(visible_rows, table.rowCount())))
    table.setFixedHeight(height + table.frameWidth() * 2 + 4)
