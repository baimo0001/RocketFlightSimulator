"""Desktop palette, typography, and small vector-style control icons."""

from dataclasses import dataclass
import tkinter as tk
from tkinter import font, ttk
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageTk


DARK = dict(BG='#171c24', PANEL='#222934', SURFACE='#2b3542', INPUT='#1a2029',
            LINE='#455366', TEXT='#eef2f7', MUTED='#b8c3d2', DIM='#9caabe',
            ACCENT='#8cbeff', BLUE='#285dab', SELECTED='#304b70',
            WARNING='#f2c482', GREEN='#80d8bf', VIEW='#151c27')
LIGHT = dict(BG='#f3f5f7', PANEL='#ffffff', SURFACE='#edf1f5', INPUT='#ffffff',
             LINE='#b8c2ce', TEXT='#182638', MUTED='#526176', DIM='#68788b',
             ACCENT='#225da8', BLUE='#255eaa', SELECTED='#dce9fa',
             WARNING='#835210', GREEN='#116e55', VIEW='#fafcfe')


@dataclass(frozen=True)
class Theme:
    BG: str
    PANEL: str
    SURFACE: str
    INPUT: str
    LINE: str
    TEXT: str
    MUTED: str
    DIM: str
    ACCENT: str
    BLUE: str
    SELECTED: str
    WARNING: str
    GREEN: str
    VIEW: str
    is_dark: bool


theme = Theme(**DARK, is_dark=True)

BODY_FONT, SMALL_FONT, DATA_FONT = 'NebulaBody', 'NebulaSmall', 'NebulaData'
BOLD_FONT, TITLE_FONT, BRAND_FONT = 'NebulaBold', 'NebulaTitle', 'NebulaBrand'
METRIC_FONT = 'NebulaMetric'


def system_is_dark(root):
    if sys.platform == 'darwin':
        try:
            return bool(int(root.tk.call('tk::unsupported::MacWindowStyle', 'isdark', root._w)))
        except tk.TclError:
            pass
    elif sys.platform == 'win32':
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                    r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as key:
                return not winreg.QueryValueEx(key, 'AppsUseLightTheme')[0]
        except OSError:
            pass
    return False


def set_text_scale(root, scale):
    root.nebula_text_scale = scale
    sizes = {BODY_FONT:13, SMALL_FONT:11, DATA_FONT:12, BOLD_FONT:13,
             TITLE_FONT:15, BRAND_FONT:17, METRIC_FONT:20}
    for name, size in sizes.items():
        root.nebula_fonts[name].configure(size=round(size*scale))
    ttk.Style(root).configure('Treeview', rowheight=max(30, font.nametofont('TkDefaultFont',root=root).metrics('linespace')+12))
    def refresh(widget):
        if hasattr(widget, 'nebula_form_rows'):
            _arrange_form(widget)
        for child in widget.winfo_children():
            refresh(child)
    refresh(root)


def form_row(parent, label, control):
    """Stack labels above fields when a split pane cannot fit both columns."""
    if not hasattr(parent, 'nebula_form_rows'):
        parent.nebula_form_rows = []
        parent.bind('<Configure>', lambda event: _arrange_form(parent), add='+')
        # Child widgets keep their master alive. Drop the extra reverse edges
        # on the UI thread instead of leaving a destroyed Tcl graph to cyclic GC.
        parent.bind('<Destroy>',lambda event: parent.nebula_form_rows.clear()
                    if event.widget is parent else None,add='+')
    parent.nebula_form_rows.append((label, control))
    _arrange_form(parent)


def _arrange_form(parent):
    if not parent.winfo_exists():
        return
    width = parent.winfo_width()
    if width < 2:
        width = 600
    scale = getattr(parent.winfo_toplevel(), 'nebula_text_scale',
                    getattr(parent._root(), 'nebula_text_scale', 1.))
    stacked = width < 510*scale
    field_width = max(8, round(18/scale))
    wrap = max(120, width-32) if stacked else min(250, int(width*.47))
    rows = parent.nebula_form_rows
    state = (stacked, field_width, wrap, len(rows))
    previous = getattr(parent, 'nebula_form_layout', None)
    if previous == state:
        return
    parent.nebula_form_layout = state
    # Building a form adds rows individually. Lay out only new rows until
    # the pane crosses a breakpoint or the effective sizing actually changes.
    regrid = previous is None or previous[0] != stacked
    if regrid:
        parent.columnconfigure(0, weight=1 if stacked else 0)
        parent.columnconfigure(1, weight=0 if stacked else 1)
    start = previous[3] if previous and previous[:3] == state[:3] else 0
    for index in range(start, len(rows)):
        label, control = rows[index]
        if not label.winfo_exists() or not control.winfo_exists():
            continue
        added = previous is None or index >= previous[3]
        if (added or field_width != previous[1]) and isinstance(control, (ttk.Entry, ttk.Combobox)):
            control.configure(width=field_width)
        if added or wrap != previous[2]:
            label.configure(wraplength=wrap)
        if not (added or regrid):
            continue
        label.grid(row=2*index, column=0, columnspan=2 if stacked else 1,
                   sticky='w', padx=(0, 0 if stacked else 16), pady=(8, 3))
        control.grid(row=2*index+1 if stacked else 2*index, column=0 if stacked else 1,
                     columnspan=2 if stacked else 1, sticky='ew', pady=(0, 5) if stacked else (8, 3))


def ask_value(parent, title, prompt, kind=str, minvalue=None, maxvalue=None):
    from tkinter import simpledialog, messagebox
    import math

    class ValueDialog(simpledialog.Dialog):
        def body(self, master):
            self.configure(background=theme.PANEL);master.configure(background=theme.PANEL)
            ttk.Label(master,text=prompt,wraplength=440).pack(anchor='w',padx=12,pady=(8,10))
            self.entry=ttk.Entry(master,width=30)
            self.entry.pack(fill='x',padx=12,pady=(0,8))
            return self.entry

        def buttonbox(self):
            box=ttk.Frame(self,padding=(12,4,12,12));box.pack(fill='x')
            ttk.Button(box,text='取消',command=self.cancel).pack(side='right',padx=(8,0))
            ttk.Button(box,text='确定',command=self.ok,style='Primary.TButton').pack(side='right')
            self.bind('<Return>',self.ok);self.bind('<Escape>',self.cancel)

        def validate(self):
            try:
                value=kind(self.entry.get().strip())
                if kind is not str and not math.isfinite(value):
                    raise ValueError('请输入有限数值')
                if minvalue is not None and value<minvalue:
                    raise ValueError(f'输入值须不小于 {minvalue:g}')
                if maxvalue is not None and value>maxvalue:
                    raise ValueError(f'输入值须不大于 {maxvalue:g}')
            except ValueError as exc:
                message='请输入有效整数' if kind is int else '请输入有效数值'
                if str(exc).startswith(('输入值','请输入有限')):
                    message=str(exc)
                messagebox.showerror('请检查输入',message,parent=self)
                return False
            self.checked=value
            return True

        def apply(self):
            self.result=self.checked

    return ValueDialog(parent,title=title).result


def configure_theme(root):
    global theme
    dark = system_is_dark(root)
    theme = Theme(**(DARK if dark else LIGHT), is_dark=dark)
    available = set(font.families(root))
    candidates = (('PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei UI', 'Noto Sans CJK SC')
                  if sys.platform == 'darwin' else
                  ('Microsoft YaHei UI', 'Microsoft YaHei', 'Noto Sans CJK SC', 'PingFang SC'))
    family = next((name for name in candidates if name in available), font.nametofont('TkDefaultFont').actual('family'))
    mono = next((name for name in ('SF Mono', 'Cascadia Mono', 'Consolas', 'Menlo') if name in available), family)
    root.nebula_fonts = {}
    for name in (BODY_FONT, SMALL_FONT, DATA_FONT, BOLD_FONT, TITLE_FONT, BRAND_FONT, METRIC_FONT):
        root.nebula_fonts[name] = font.Font(root, name=name, family=mono if name==DATA_FONT else family,
                                          weight='bold' if name in (BOLD_FONT,TITLE_FONT,BRAND_FONT,METRIC_FONT) else 'normal')
    regular, bold = BODY_FONT, (family,13,'bold')
    for name in ('TkDefaultFont', 'TkTextFont', 'TkMenuFont', 'TkHeadingFont', 'TkCaptionFont', 'TkSmallCaptionFont'):
        font.nametofont(name, root=root).configure(family=family, size=13 if name!='TkSmallCaptionFont' else 11)
    set_text_scale(root, 1.)
    root.configure(bg=theme.BG)
    root.option_add('*Font', regular)
    root.option_add('*Listbox.background', theme.INPUT)
    root.option_add('*Listbox.foreground', theme.TEXT)
    root.option_add('*Listbox.selectBackground', theme.SELECTED)
    root.option_add('*Listbox.selectForeground', theme.TEXT)
    style = ttk.Style(root)
    style.theme_use('clam')
    style.configure('.', font=regular, background=theme.PANEL, foreground=theme.TEXT,
                    bordercolor=theme.LINE, lightcolor=theme.PANEL, darkcolor=theme.PANEL, troughcolor=theme.INPUT,
                    selectbackground=theme.SELECTED, selectforeground=theme.TEXT, focuscolor=theme.ACCENT)
    style.configure('Shell.TFrame', background=theme.BG)
    style.configure('Shell.TLabel', background=theme.BG, foreground=theme.MUTED, font=SMALL_FONT)
    style.configure('Brand.TLabel', background=theme.BG, foreground=theme.TEXT, font=BRAND_FONT)
    style.configure('PanelTitle.TLabel', font=TITLE_FONT)
    style.configure('Subtitle.TLabel', foreground=theme.MUTED, font=SMALL_FONT)
    style.configure('Warning.TLabel', foreground=theme.WARNING)
    style.configure('Metric.TFrame', background=theme.SURFACE)
    style.configure('MetricCaption.TLabel', background=theme.SURFACE, foreground=theme.MUTED, font=SMALL_FONT)
    style.configure('MetricValue.TLabel', background=theme.SURFACE, foreground=theme.TEXT, font=METRIC_FONT)
    style.configure('TButton', font='TkDefaultFont', background=theme.SURFACE, borderwidth=1, padding=(11, 7), anchor='center', width=0)
    style.map('TButton', background=[('disabled', theme.PANEL), ('pressed', theme.SELECTED), ('active', theme.SELECTED)],
              foreground=[('disabled', theme.DIM)], bordercolor=[('focus', theme.ACCENT), ('active', theme.ACCENT)])
    style.configure('Primary.TButton', font=bold, background=theme.BLUE, foreground='#ffffff',
                    bordercolor=theme.BLUE, padding=(14, 7))
    style.map('Primary.TButton', background=[('disabled', theme.SURFACE), ('pressed', theme.BLUE), ('active', theme.BLUE)],
              foreground=[('disabled', theme.DIM)], bordercolor=[('focus', theme.ACCENT), ('active', theme.ACCENT)])
    style.configure('Tool.TButton', padding=(10, 7))
    style.configure('Component.TButton', padding=(8, 7), font=bold)
    style.configure('TNotebook', background=theme.BG, borderwidth=0, tabmargins=(0, 0, 0, 0))
    tab_surfaces = []
    # Tk replicates the centre of image elements; it does not scale it. An
    # 8x8 surface with border=3 made each tab paint thousands of 2x2 tiles.
    # A larger flat centre keeps repaint work small, including at high DPI.
    for color, edge in [(theme.BG, theme.LINE), (theme.PANEL, theme.ACCENT), (theme.SURFACE, theme.LINE)]:
        surface = Image.new('RGB', (256, 64), color)
        ImageDraw.Draw(surface).rectangle((0, 62, 255, 63), fill=edge)
        tab_surfaces.append(ImageTk.PhotoImage(surface, master=root))
    root.nebula_tab_surfaces = tab_surfaces
    normal, selected, hover = tab_surfaces
    style.element_create('NebulaTab.surface', 'image', normal, ('selected', selected),
                         ('active', hover), border=3, width=8, height=8, sticky='nsew')
    style.layout('TNotebook.Tab', [('NebulaTab.surface', {'sticky': 'nsew', 'children': [
        ('Notebook.padding', {'sticky': 'nsew', 'children': [('Notebook.label', {'sticky': 'nsew'})]})]})])
    style.configure('TNotebook.Tab', font='TkDefaultFont', background=theme.BG, foreground=theme.MUTED, padding=(13, 6), borderwidth=0)
    style.map('TNotebook.Tab', background=[('selected', theme.PANEL), ('active', theme.SURFACE)],
              foreground=[('selected', theme.ACCENT), ('active', theme.TEXT)])
    style.configure('Workspace.TNotebook.Tab', padding=(17, 9), font=bold)
    style.configure('TEntry', fieldbackground=theme.INPUT, insertcolor=theme.TEXT, padding=(8, 6))
    style.map('TEntry', bordercolor=[('focus', theme.ACCENT)])
    style.configure('TCombobox', fieldbackground=theme.INPUT, arrowcolor=theme.MUTED, padding=(8, 6))
    style.map('TCombobox', fieldbackground=[('readonly', theme.INPUT)], foreground=[('readonly', theme.TEXT)],
              selectbackground=[('readonly', theme.INPUT)], selectforeground=[('readonly', theme.TEXT)],
              bordercolor=[('focus', theme.ACCENT)])
    style.configure('TCheckbutton', indicatorbackground=theme.INPUT, indicatorforeground=theme.TEXT,
                    indicatorcolor=theme.INPUT, padding=(3, 2))
    style.map('TCheckbutton', background=[('active', theme.PANEL)],
              indicatorbackground=[('selected', theme.BLUE)], indicatorcolor=[('selected', theme.BLUE)])
    style.configure('TLabelframe', background=theme.PANEL, borderwidth=1, relief='solid')
    style.configure('TLabelframe.Label', foreground=theme.MUTED, background=theme.PANEL, font=bold)
    style.configure('Treeview', fieldbackground=theme.INPUT, background=theme.INPUT, foreground=theme.TEXT, font='TkDefaultFont',
                    rowheight=max(30, font.nametofont('TkDefaultFont',root=root).metrics('linespace')+12), borderwidth=1, padding=3)
    style.map('Treeview', background=[('selected', theme.SELECTED)], foreground=[('selected', theme.TEXT)])
    style.configure('Treeview.Heading', font=bold, background=theme.SURFACE, relief='flat', padding=(5, 5))
    style.map('Treeview.Heading', background=[('active', theme.SURFACE)])
    style.configure('Vertical.TScrollbar', background=theme.SURFACE, arrowcolor=theme.MUTED, gripcount=0, width=13)
    style.map('Vertical.TScrollbar', background=[('active', theme.LINE)])
    style.configure('TPanedwindow', background=theme.LINE, sashthickness=5)
    style.configure('TSeparator', background=theme.LINE)
    style.configure('Horizontal.TProgressbar', background=theme.BLUE, borderwidth=0, thickness=4)
    style.configure('TMenubutton', padding=(10,7), background=theme.SURFACE, foreground=theme.TEXT, arrowcolor=theme.MUTED)
    return family


def make_icon(root, name, color=None, points=12):
    """Draw an original pictogram on a proportionally scaled 24-unit grid."""
    color = color or theme.ACCENT
    size = max(14, round(root.winfo_fpixels(f'{points}p')))
    image = Image.new('RGBA', (96, 96))
    draw = ImageDraw.Draw(image)

    def line(*coords):
        draw.line([(x * 4, y * 4) for x, y in coords], fill=color, width=6, joint='curve')

    def box(x1, y1, x2, y2):
        draw.rounded_rectangle((x1*4, y1*4, x2*4, y2*4), radius=4, outline=color, width=6)

    if name in ('project', 'stage', 'nose'):
        line((2, 12), (10, 6), (20, 6), (20, 18), (10, 18), (2, 12))
        if name != 'nose':
            line((10, 6), (10, 18))
        if name == 'project':
            line((20, 9), (23, 6), (23, 18), (20, 15))
    elif name in ('tube', 'motor', 'mass', 'part', 'structure'):
        box(4, 6, 20, 18)
        if name in ('tube', 'motor', 'structure'):
            line((8, 6), (8, 18)); line((16, 6), (16, 18))
        else:
            line((9, 6), (9, 3), (15, 3), (15, 6))
    elif name == 'fins':
        line((3, 19), (12, 5), (19, 5), (22, 19), (3, 19))
    elif name == 'recovery':
        line((3, 12), (5, 7), (9, 5), (15, 5), (19, 7), (21, 12), (3, 12), (12, 21), (21, 12))
        line((9, 12), (12, 21), (15, 12))
    elif name == 'open':
        line((3, 19), (3, 5), (10, 5), (13, 8), (21, 8), (21, 12))
        line((3, 19), (7, 11), (23, 11), (19, 19), (3, 19))
    elif name == 'save':
        box(4, 4, 20, 20); line((8, 4), (8, 10), (16, 10), (16, 4)); box(8, 14, 16, 20)
    elif name == 'new':
        line((5, 3), (14, 3), (19, 8), (19, 21), (5, 21), (5, 3))
        line((14, 3), (14, 8), (19, 8)); line((8, 14), (16, 14)); line((12, 10), (12, 18))
    elif name == 'run':
        draw.polygon([(8*4, 4*4), (20*4, 12*4), (8*4, 20*4)], fill=color)
    elif name == 'edit':
        line((4, 19), (7, 12), (16, 3), (21, 8), (12, 17), (4, 19)); line((14, 5), (19, 10))
    elif name == 'add':
        line((5, 12), (19, 12)); line((12, 5), (12, 19))
    elif name == 'check':
        line((4, 12), (10, 18), (21, 6))
    elif name == 'export':
        line((5, 13), (5, 20), (20, 20), (20, 13)); line((12, 16), (12, 4), (8, 8))
        line((12, 4), (16, 8))
    elif name == 'fit':
        line((4, 9), (4, 4), (9, 4)); line((15, 4), (20, 4), (20, 9))
        line((4, 15), (4, 20), (9, 20)); line((15, 20), (20, 20), (20, 15))
    return ImageTk.PhotoImage(image.resize((size, size), Image.Resampling.LANCZOS), master=root)


def company_logo(root, points=32):
    """Load the bundled original company mark at the display's pixel density."""
    size=max(28,round(root.winfo_fpixels(f'{points}p')))
    with Image.open(Path(__file__).with_name('assets')/'company-logo.png') as source:
        image=source.convert('RGBA')
        image.thumbnail((size,size),Image.Resampling.LANCZOS)
    return ImageTk.PhotoImage(image,master=root)


def style_plot(figure):
    """Style embedded plots without changing the exported report theme."""
    from matplotlib.colors import to_hex, to_rgba

    figure.set_facecolor(theme.VIEW)
    colors = {'#087f8c': theme.ACCENT, '#2479b5': theme.ACCENT, '#74a222': theme.GREEN,
              '#d08b26': theme.WARNING, '#b8802c': theme.WARNING,
              '#c44444': '#e6819b' if theme.is_dark else '#b3264c',
              '#243c51': theme.TEXT, '#b27626': theme.WARNING, '#467fb6': theme.ACCENT}
    if figure._suptitle is not None:
        figure._suptitle.set_color(theme.TEXT)
        figure._suptitle.set_fontsize(12)

    def visible_color(color):
        replacement = colors.get(to_hex(color))
        return to_rgba(replacement, to_rgba(color)[3]) if replacement else color

    for axis in figure.axes:
        axis.set_facecolor(theme.VIEW)
        axis.title.set_color(theme.TEXT)
        axis.title.set_fontsize(12)
        axis.tick_params(colors=theme.MUTED, labelsize=10, grid_color=theme.LINE)
        axis.xaxis.label.set_color(theme.MUTED)
        axis.yaxis.label.set_color(theme.MUTED)
        axis.xaxis.label.set_fontsize(11)
        axis.yaxis.label.set_fontsize(11)
        for spine in axis.spines.values():
            spine.set_color(theme.LINE)
        for line in axis.lines:
            line.set_color(colors.get(line.get_color(), line.get_color()))
        for label in axis.texts:
            label.set_color(theme.TEXT)
            label.set_fontsize(max(10,label.get_fontsize()))
        legend = axis.get_legend()
        if legend:
            legend.get_frame().set_facecolor(theme.PANEL)
            legend.get_frame().set_edgecolor(theme.LINE)
            for text in legend.get_texts():
                text.set_color(theme.TEXT)
                text.set_fontsize(10)
            for line in legend.get_lines():
                line.set_color(colors.get(line.get_color(), line.get_color()))
        # Scatter markers and histogram/sensitivity bars are collections and
        # patches, not Line2D artists. Preserve their alpha while adapting them.
        handles = legend.legend_handles if legend else []
        for artist in [*axis.collections, *handles]:
            if hasattr(artist, 'get_facecolors'):
                artist.set_facecolors([visible_color(c) for c in artist.get_facecolors()])
                artist.set_edgecolors([visible_color(c) for c in artist.get_edgecolors()])
        for patch in [*axis.patches, *(legend.get_patches() if legend else [])]:
            patch.set_facecolor(visible_color(patch.get_facecolor()))
            patch.set_edgecolor(visible_color(patch.get_edgecolor()))
