"""Render complete Matplotlib frames off the Tk event loop."""

from copy import deepcopy
from concurrent.futures import Future
from dataclasses import dataclass
import logging
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.figure import Figure
from PIL import Image, ImageTk

from . import ui_style as ui
from .report import flight_markers, make_figure


log = logging.getLogger(__name__)


def _arrange_flight(figure):
    """Size a dual-axis pane once per resize. Do not solve layout on each edit."""
    width, height = figure.get_size_inches()
    fixed = width >= 4.5 and height >= .9
    compact = fixed and height < 1.35
    figure.set_layout_engine('none' if fixed else 'constrained')
    legend = figure.axes[0].get_legend()
    # The two-line legend would cover the time scale in a shallow pane.
    legend.set_loc('center right' if compact else 'upper right')
    legend.set_bbox_to_anchor((1., .5) if compact else None, transform=figure.transFigure)
    bottom, top = (.62, .22) if height >= 2.4 else (.50, .11)
    if compact:
        bottom, top = .37, .09
    for axis in figure.axes:
        axis.tick_params(labelsize=8 if compact else 10, pad=1 if compact else 3.5)
        axis.xaxis.label.set_size(8 if compact else 11)
        axis.xaxis.labelpad = 1 if compact else 4
        axis.yaxis.label.set_size(8 if compact else 11)
        # Center long vertical labels in the whole pane when headroom is tight.
        center = (height/2 - bottom)/(height - bottom - top) if fixed and height < 1.65 else .5
        axis.yaxis.label.set_y(center)
        if fixed:
            left, right = (.70, 2.55) if compact else (.87, .94)
            axis.set_position((left/width, bottom/height,
                               1.-(left+right)/width, 1.-(bottom+top)/height))
        else:
            axis.set_in_layout(True)


def _arrange_short_pane(figure, kind, short):
    """Fit two stacked plots (or the motor grid) into a wide, short pane."""
    from matplotlib.ticker import AutoLocator, MaxNLocator

    width, height = figure.get_size_inches()
    count = len(figure.axes)
    top = .22
    if figure._suptitle is not None:
        top = .42
        figure._suptitle.set_fontsize(8 if short else 12)
        if short:
            figure._suptitle.set_position((.5, .995))
    figure.set_layout_engine('none' if short else 'constrained')
    for index, axis in enumerate(figure.axes):
        if short:
            left = .39 if kind == 'motor' else .47
            if not axis.axison:
                left = .02
            right = 1.2 if kind == 'aerodynamics' else .09
            axis.set_position((index/count + left/width, .36/height,
                               1/count - (left+right)/width, 1-(top+.36)/height))
        else:
            axis.set_in_layout(True)
        for text in axis.texts:
            text.set_fontsize(8 if short else 12)
        if not axis.axison:
            continue
        # Above the plot there is room for an unabridged vertical-axis label.
        axis.yaxis.label.set_visible(not short)
        axis.set_title(axis.get_ylabel() if short else '', fontsize=8 if short else 12, pad=2)
        if index == 0 and kind != 'motor':
            axis.set_xlabel(figure.axes[1].get_xlabel() if short else '')
            axis.tick_params(labelbottom=short or kind == 'stability')
        axis.xaxis.label.set_size(8 if short else 11)
        axis.xaxis.labelpad = 1 if short else 4
        axis.tick_params(labelsize=7 if short else 10, pad=1 if short else 3.5)
        axis.xaxis.set_major_locator(MaxNLocator(max(2, int(width/count*1.6))) if short else AutoLocator())
        axis.yaxis.set_major_locator(MaxNLocator(max(2, int(height*2))) if short else AutoLocator())
        if kind == 'aerodynamics':
            if short:
                axis.legend(loc='center left', bbox_to_anchor=(1., .5), fontsize=7, frameon=False,
                            labelcolor=ui.theme.TEXT, handlelength=1., handletextpad=.4, labelspacing=.15)
            else:
                legend = axis.legend(loc='upper left' if index else 'best', ncol=3 if index else 1,
                                     fontsize=10, labelcolor=ui.theme.TEXT)
                legend.get_frame().set_facecolor(ui.theme.PANEL)
                legend.get_frame().set_edgecolor(ui.theme.LINE)
        elif axis.get_legend():
            for text in axis.get_legend().get_texts():
                text.set_fontsize(7 if short else 10)


def _arrange_recovery(figure):
    """Reserve a square for the ground track even in a short desktop pane."""
    from matplotlib.ticker import MaxNLocator

    width, height = figure.get_size_inches()
    if width < 3.2 or height < .8:
        return
    altitude, ground = figure.axes
    figure.set_layout_engine('none')
    compact = height < 2.2 or width < 6.
    left = .53 if compact else .65
    bottom = .41 if compact else .52
    space = height - bottom - .12
    side = min(space, .28*width)
    legend_width = min(width*.26, 1.1 if compact else 1.7)
    right = width - left - side
    split = right - legend_width
    altitude.set_position([left/width, bottom/height, (split-left)/width, space/height])
    ground.set_position([right/width, (bottom+(space-side)/2)/height, side/width, side/height])
    ground.yaxis.tick_right()
    ground.yaxis.set_label_position('right')
    if ground.get_legend():
        ground.get_legend().remove()
    for axis in (altitude, ground):
        axis.tick_params(labelsize=8 if compact else 10, pad=2)
        axis.xaxis.label.set_size(8 if compact else 10)
        axis.yaxis.label.set_size(8 if compact else 10)
        axis.xaxis.set_major_locator(MaxNLocator(max(2, int(axis.get_position().width*width*1.6))))
        axis.yaxis.set_major_locator(MaxNLocator(max(2, int(axis.get_position().height*height*2.5))))
    handles, labels = altitude.get_legend_handles_labels()
    # Keep the three trajectories readable without covering the curves.
    if compact:
        pairs = [(h, text) for h, text in zip(handles, labels, strict=True)
                 if text in ('箭体', '下段', '上段', '滑翔机')]
        if pairs:
            handles, labels = zip(*pairs, strict=True)
    altitude.legend(handles, labels, loc='center left', bbox_to_anchor=(1.02, .5),
                    borderaxespad=0, frameon=False, labelcolor=ui.theme.TEXT,
                    fontsize=8 if compact else 9, handlelength=1.4, handletextpad=.4, labelspacing=.4)


@dataclass(frozen=True)
class PlotView:
    width: int
    height: int
    dpi: float
    limits: tuple


def _scale_flight(figure):
    # Vertical guides share their time coordinate with the marker dots. Using
    # their mixed axes/data transform can round the endpoint after zoom or DPI
    # changes. Take limits directly from the two curves and all event dots.
    left, right = figure.axes
    for axis in (left, right):
        path = axis.lines[0].get_path()
        if path.vertices.size:
            axis.dataLim.update_from_path(path, ignore=True)
            if axis is left:
                for marker in left.lines[1::2]:
                    axis.dataLim.update_from_path(marker.get_path(), ignore=False)
        else:
            axis.relim()
        axis.autoscale(enable=True)


def _update_flight(figure, result):
    """Refresh one owner's artists from full-resolution samples, including marker times."""
    flight = result['flight']
    samples = flight['samples']
    left, right = figure.axes
    times = [r['time_s'] for r in samples]
    left.lines[0].set_data(times, [r['altitude_m'] for r in samples])
    right.lines[0].set_data(times, [r['velocity_m_s'] for r in samples])
    for i, event in enumerate(flight_markers(flight)):
        t = event['time_s']
        left.lines[1+2*i].set_data([t], [event['altitude_m']])
        left.lines[2+2*i].set_xdata([t, t])
    if figure.get_constrained_layout():
        for axis in (left, right):
            axis._set_position(axis.get_subplotspec().get_position(figure))
    _scale_flight(figure)


class PlotRenderer:
    """Keep the Agg figure and its renderer on the drawing worker."""

    def __init__(self, result, kind):
        self.result = result
        self.kind = kind
        self.canvas = None
        self.layout_size = None
        self.short = False

    def prepare(self):
        if self.canvas is None:
            figure = make_figure(self.result, self.kind)
            ui.style_plot(figure)
            if self.kind == 'flight_combined':
                _scale_flight(figure)
            self.canvas = FigureCanvasAgg(figure)
        elif self.result is not None:
            _update_flight(self.canvas.figure, self.result)
        self.result = None

    def _prepare(self, view):
        self.prepare()
        figure = self.canvas.figure
        figure.set_dpi(view.dpi)
        figure.set_size_inches(view.width / view.dpi, view.height / view.dpi, forward=False)
        size = (view.width, view.height, view.dpi)
        if self.kind == 'separation' and self.layout_size != size:
            _arrange_recovery(figure)
        if self.kind in ('motor', 'stability', 'aerodynamics') and self.layout_size != size:
            w, h = figure.get_size_inches()
            short = w >= 4.5 and .8 <= h < 2.8
            if short or self.short:
                _arrange_short_pane(figure, self.kind, short)
            self.short = short
        if self.kind == 'flight_combined' and self.layout_size != size:
            _arrange_flight(figure)
        self.layout_size = size
        for axis, limits in zip(figure.axes, view.limits, strict=False):
            axis._set_view(limits)
        return figure

    def render(self, view):
        figure = self._prepare(view)
        # Copy the navigation state before draw() creates hundreds of cached
        # tick artists. The Tk figure never paints those artists itself.
        interaction_figure = deepcopy(figure) if not view.limits else None
        self.canvas.draw()
        pixels = self.canvas.buffer_rgba()
        # Take one owned snapshot before Agg reuses this buffer for the next frame.
        size = (pixels.shape[1], pixels.shape[0])
        image = Image.frombuffer('RGBA', size, pixels, 'raw', 'RGBA', 0, 1).copy()
        positions = [(axis.get_position(original=True).bounds, axis.get_position().bounds)
                     for axis in figure.axes]
        # The toolbar needs a local figure for navigation. Once initialized, it
        # keeps its own axes and sends only the view limits back to Agg.
        return image, positions, interaction_figure

    def save(self, view, path, file_format):
        self._prepare(view).savefig(path, format=file_format)


@dataclass
class PreparedPlot:
    """One worker-owned frame, with no Tk resources until its tab opens."""
    renderer: PlotRenderer
    view: PlotView
    future: Future

    @classmethod
    def start(cls, result, kind, reference, executor):
        renderer = PlotRenderer(result, kind)
        view = PlotView(reference.width, reference.height, reference.dpi, ())
        return cls(renderer, view, executor.submit(renderer.render, view))


class PlotCanvas(FigureCanvasTkAgg):
    """Keep the previous Tk image on screen until a new frame is ready."""

    def __init__(self, result, kind, master, executor, on_ready=None):
        self.executor = executor
        self.on_ready = on_ready
        self.preload_view = None
        self.plot_renderer = PlotRenderer(result, kind)
        # Start work once the widget has a usable size. Preparing a figure
        # while building its toolbar contends with Tk and wastes work on
        # fast switches where the page never becomes visible.
        self.request = self.presented = None
        self.render_future = self.save_future = None
        self.resize_job = self.poll_job = None
        self.closed = False
        super().__init__(Figure(figsize=(4, 2)), master)
        widget = self.get_tk_widget()
        widget.configure(background=ui.theme.VIEW)
        widget.itemconfigure(self._tkcanvas_image_region, anchor='nw')
        widget.coords(self._tkcanvas_image_region, 0, 0)
        self.loading = widget.create_text(0, 0, text='正在生成曲线…', fill=ui.theme.MUTED)
        widget.bind('<Map>', self.resize, add='+')
        self.mpl_connect('close_event', self._close_plot)

    def refresh_flight(self, result):
        """Reuse an idle chart only. Active pan, zoom, save or render keeps its own result."""
        widget = self.get_tk_widget()
        if (self.closed or self.plot_renderer.kind != 'flight_combined'
                or not widget.winfo_ismapped() or self.presented is None
                or self.render_future is not None or self.save_future is not None
                or self.resize_job is not None or self.toolbar.mode
                # Avoid a long synchronous relim() in Tk. Dense curves use the
                # original all-worker construction path, never fewer samples.
                or len(result['flight']['samples']) > 25_000
                or len(self.figure.axes[0].lines) != 1+2*len(flight_markers(result['flight']))):
            return False
        # These are the toolbar's private axes, never the worker's Agg figure.
        _update_flight(self.figure, result)
        self.toolbar.update()
        self.toolbar.set_message('')
        self.toolbar.disable_tools()
        widget.itemconfigure(self._tkcanvas_image_region, image='')
        self.loading = widget.create_text(widget.winfo_width()/2, widget.winfo_height()/2,
                                          text='正在更新曲线…', fill=ui.theme.MUTED)
        self.presented = self.request = None
        self.plot_renderer.result = result
        # draw() here only submits work to Agg. Let it overlap the remaining
        # Tk updates. The presentation path checks for intervening resizes.
        self.draw()
        return True

    def use_prepared(self, prepared):
        """Transfer ownership of an idle render, including its navigation axes."""
        self.plot_renderer = prepared.renderer
        self._set_device_pixel_ratio(prepared.view.dpi / self.figure._original_dpi)
        self.preload_view = self.request = self.rendering = prepared.view
        self.render_future = prepared.future
        self._poll()

    def preload(self, reference_view):
        """Prepare this tab's first frame using the visible sibling's size."""
        limits = tuple(axis._get_view() for axis in self.figure.axes)
        view = PlotView(reference_view.width, reference_view.height, reference_view.dpi, limits)
        self._set_device_pixel_ratio(view.dpi / self.figure._original_dpi)
        self.preload_view = self.request = view
        if self.render_future is None:
            self._start_render()

    def resize(self, event):
        widget = self.get_tk_widget()
        if self.loading is not None:
            widget.coords(self.loading, widget.winfo_width() / 2, widget.winfo_height() / 2)
        if self.resize_job is not None:
            widget.after_cancel(self.resize_job)
            self.resize_job = None
        if self.request is not None and self.request == self._view():
            return
        self.resize_job = widget.after(3 if self.loading is not None else 55, self._draw_after_resize)

    def _draw_after_resize(self):
        self.resize_job = None
        self.draw()

    def _view(self):
        widget = self.get_tk_widget()
        return PlotView(widget.winfo_width(), widget.winfo_height(), self.figure.dpi,
                        tuple(axis._get_view() for axis in self.figure.axes))

    def draw(self):
        widget = self.get_tk_widget()
        if self.closed or not widget.winfo_ismapped():
            return
        view = self._view()
        if min(view.width, view.height) <= 1 or view == self.request:
            return
        self.request = view
        if self.render_future is None:
            self._start_render()

    def _start_render(self):
        self.rendering = self.request
        self.render_future = self.executor.submit(self.plot_renderer.render, self.rendering)
        self._queue_poll()

    def _queue_poll(self):
        if self.poll_job is None and (self.render_future is not None or self.save_future is not None):
            self.poll_job = self.get_tk_widget().after(5 if self.loading is not None else 16, self._poll)

    def _poll(self):
        self.poll_job = None
        if self.render_future is not None and self.render_future.done():
            completed = self.render_future
            self.render_future = None
            frame = None
            try:
                frame = completed.result()
            except Exception:
                log.exception('Could not draw plot')
                if self.loading is not None:
                    self.get_tk_widget().itemconfigure(self.loading, text='曲线生成失败')
            mapped = self.get_tk_widget().winfo_ismapped()
            if self.rendering != self.request and (mapped or self.preload_view == self.request):
                self._start_render()
            elif (frame is not None and self.rendering == self.request
                  and ((self.rendering == self._view())
                       or (not mapped and self.rendering == self.preload_view))):
                self._present(*frame)
            else:
                # Retry the same geometry when an unmounted view is shown again.
                self.request = None
        if self.save_future is not None and self.save_future.done():
            completed = self.save_future
            self.save_future = None
            self.toolbar.set_save_available(True)
            try:
                completed.result()
            except Exception as error:
                messagebox.showerror('图表保存失败', str(error), parent=self.get_tk_widget())
        if not self.closed:
            self._queue_poll()

    def _present(self, image, positions, interaction_figure):
        widget = self.get_tk_widget()
        view = self.rendering
        if interaction_figure is not None:
            # Preserve the callbacks already registered by the Tk toolbar.
            interaction_figure._canvas_callbacks = self.callbacks
            interaction_figure._original_dpi = self.figure._original_dpi
            interaction_figure.set_canvas(self)
            self.figure = interaction_figure
            self.figure.set_dpi(view.dpi)
        self.figure.set_size_inches(view.width / view.dpi, view.height / view.dpi, forward=False)
        for axis, (original, active) in zip(self.figure.axes, positions, strict=True):
            axis._set_position(original, 'original')
            axis._set_position(active, 'active')
        # refresh_flight detached this bitmap before starting the new render.
        # A resized or still-visible frame needs its own Tk image.
        photo = self._tkphoto
        if (self.loading is not None and isinstance(photo, ImageTk.PhotoImage)
                and image.size == (photo.width(), photo.height())):
            photo.paste(image)
        else:
            photo = ImageTk.PhotoImage(image, master=widget)
        widget.itemconfigure(self._tkcanvas_image_region, image=photo)
        self._tkphoto = photo
        if self.loading is not None:
            widget.delete(self.loading)
            self.loading = None
            self.toolbar.enable_tools()
        self.presented = self.request = PlotView(view.width, view.height, view.dpi,
                                                  tuple(axis._get_view() for axis in self.figure.axes))
        self.preload_view = None
        if self.on_ready is not None:
            self.on_ready(self)

    def save_plot(self, path, file_format):
        if self.save_future is None and self.presented is not None and not self.closed:
            self.save_future = self.executor.submit(self.plot_renderer.save, self._view(), path, file_format)
            self.toolbar.set_save_available(False)
            self._queue_poll()

    def _close_plot(self, event):
        self.closed = True
        self.on_ready = None
        widget = self.get_tk_widget()
        for job in (self.resize_job, self.poll_job, self._idle_draw_id):
            if job is not None:
                widget.after_cancel(job)
        if self.render_future is not None:
            self.render_future.cancel()
        # Destroy Tk resources on their owning thread, before the remaining
        # Python figure cycles can be collected by an allocation-heavy worker.
        self._tkphoto = None
        self.figure.set_canvas(None)
        # NavigationToolbar owns the canvas too. Break the reverse link before
        # a worker's cyclic GC can reclaim a destroyed Tk object graph.
        self.toolbar = None


class ChineseToolbar(NavigationToolbar2Tk):
    toolitems = (('Home', '恢复原始视图', 'home', 'home'),
                 ('Back', '返回上一个视图', 'back', 'back'),
                 ('Forward', '前往下一个视图', 'forward', 'forward'),
                 (None, None, None, None), ('Pan', '拖动以平移视图', 'move', 'pan'),
                 ('Zoom', '框选缩放区域', 'zoom_to_rect', 'zoom'),
                 (None, None, None, None), ('Save', '保存当前图表', 'filesave', 'save_figure'))

    def __init__(self, *args, **kwargs):
        # Matplotlib creates its label font after constructing the buttons.
        self._label_font = 'TkDefaultFont'
        super().__init__(*args, **kwargs)
        self.configure(bg=ui.theme.PANEL, bd=0)
        for child in self.winfo_children():
            child.configure(background=ui.theme.PANEL)
            if isinstance(child, tk.Label):
                child.configure(foreground=ui.theme.MUTED)
        for button in self._buttons.values():
            self._set_image_for_button(button)
            button.configure(state='disabled')
        self._label_font.configure(size=11)

    def _Button(self, text, image_file, toggle, command):
        # Avoid loading both the default and themed icons for every toolbar.
        button = super()._Button(text, None, toggle, command)
        button._image_file = image_file
        return button

    def set_message(self, message):
        message=str(message).replace('pan/zoom','平移视图').replace('zoom rect','框选缩放')
        super().set_message(message)

    def disable_tools(self):
        for button in self._buttons.values():
            button.configure(state='disabled')

    def enable_tools(self):
        for button in self._buttons.values():
            button.configure(state='normal')
        self.set_history_buttons()

    def set_save_available(self, available):
        self._buttons['Save'].configure(state='normal' if available else 'disabled')

    def destroy(self):
        if getattr(self, '_nebula_destroyed', False):
            return
        self._nebula_destroyed = True
        super().destroy()
        for button in self._buttons.values():
            button._ntimage = button._ntimage_alt = None
            if hasattr(button, 'var'):
                button.var = None
        self._buttons.clear()
        self.message = self._label_font = None
        self.canvas.toolbar = None
        self.canvas = None

    def _set_image_for_button(self, button):
        button.configure(bg=ui.theme.PANEL, fg=ui.theme.TEXT, activebackground=ui.theme.SELECTED,
                         activeforeground=ui.theme.TEXT, highlightthickness=0)
        if isinstance(button, tk.Checkbutton):
            button.configure(selectcolor=ui.theme.SELECTED)
        # PhotoImages can only be reused in the same Tcl interpreter.
        root = self._root()
        if not hasattr(root, 'nebula_plot_icons'):
            root.nebula_plot_icons = {}
        key = (button._image_file, button.winfo_pixels('18p'), ui.theme.is_dark)
        icons = root.nebula_plot_icons
        if key not in icons:
            super()._set_image_for_button(button)
            options = {'image': button.cget('image')}
            if isinstance(button, tk.Checkbutton):
                options['selectimage'] = button.cget('selectimage')
            icons[key] = button._ntimage, button._ntimage_alt, options
        else:
            button._ntimage, button._ntimage_alt, options = icons[key]
            button.configure(**options, height='18p', width='18p')

    def save_figure(self, *args):
        formats = self.canvas.get_supported_filetypes_grouped()
        labels={'png':'PNG 图像','pdf':'PDF 文档','svg':'SVG 矢量图','jpeg':'JPEG 图像',
                'jpg':'JPEG 图像','tif':'TIFF 图像','tiff':'TIFF 图像','eps':'EPS 矢量图',
                'ps':'PostScript 文档','raw':'原始位图','rgba':'原始位图（透明通道）',
                'svgz':'压缩 SVG 矢量图','webp':'WebP 图像'}
        choices={labels.get(exts[0],name):exts for name,exts in sorted(formats.items())}
        selected = tk.StringVar(self, labels['png'])
        filename = filedialog.asksaveasfilename(
            parent=self, title='保存图表', initialfile='仿真曲线',
            filetypes=[(name,tuple(f'*.{ext}' for ext in exts)) for name,exts in choices.items()],
            typevariable=selected)
        if filename:
            path = Path(filename)
            file_format = path.suffix.removeprefix('.') or choices.get(selected.get(), ['png'])[0]
            if not path.suffix:
                path = path.with_suffix('.' + file_format)
            self.canvas.save_plot(path, file_format)
