import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch

TXT1, TXT2 = "#191919", "#555555"
AZUL, AZUL_C = "#257de0", "#e9f2fd"
LAR, LAR_C = "#f47230", "#fdebe1"
AQUA, AQUA_C = "#00a383", "#dcf4ee"
CINZA_C = "#f3f3f3"

fig, ax = plt.subplots(figsize=(10.8, 4.9))
ax.set_xlim(0, 11.05)
ax.set_ylim(0.22, 5.5)
ax.axis("off")
plt.rcParams["font.family"] = "DejaVu Sans"

def caixa(x, y, w, h, texto, fc, ec, fs=7.2, peso="normal", raio=0.06, lw=1.0, cor_txt=TXT1, ls="-"):
    p = FancyBboxPatch((x, y), w, h, boxstyle=f"round,pad=0,rounding_size={raio}",
                       fc=fc, ec=ec, lw=lw, ls=ls)
    ax.add_patch(p)
    if texto:
        ax.text(x + w / 2, y + h / 2, texto, ha="center", va="center", fontsize=fs,
                fontweight=peso, color=cor_txt, linespacing=1.15)

def seta(x0, y0, x1, y1, cor=TXT2, lw=1.0, ls="-", estilo="-|>"):
    a = FancyArrowPatch((x0, y0), (x1, y1), arrowstyle=estilo, mutation_scale=9,
                        color=cor, lw=lw, linestyle=ls, shrinkA=0, shrinkB=0)
    ax.add_patch(a)

linhas_y = [3.25, 1.85, 0.45]   # base de cada porta
h_porta = 1.05
# ---- Fontes
for i, y in enumerate(linhas_y):
    caixa(0.05, y + 0.27, 0.75, 0.5, f"Fonte {i}\nPoisson", CINZA_C, "#9a9a9a", fs=7)
    seta(0.8, y + 0.52, 1.0, y + 0.52)

# ---- Portas de entrada
xe, we = 1.0, 3.5
sub_e = ["Terminação\nde linha", "Processam.\nde enlace", "Consulta à\ntabela (LPM)", "Fila de\nentrada"]
for i, y in enumerate(linhas_y):
    caixa(xe, y, we, h_porta, "", AZUL_C, AZUL, lw=1.1)
    ax.text(xe + 0.08, y + h_porta - 0.1, f"Porta de entrada {i}", fontsize=7, color=AZUL,
            fontweight="bold", va="top")
    ws = 0.78
    for k, t in enumerate(sub_e):
        x = xe + 0.1 + k * (ws + 0.06)
        caixa(x, y + 0.1, ws, 0.58, t, "white", AZUL, fs=6.2, raio=0.04, lw=0.8)

# ---- Elemento de comutação
xc, wc = 4.8, 1.3
caixa(xc, 0.3, wc, 4.15, "", LAR_C, LAR, lw=1.2)
ax.text(xc + wc / 2, 2.62, "Elemento de\ncomutação", ha="center", va="center", fontsize=8,
        fontweight="bold", color=TXT1)
ax.text(xc + wc / 2, 2.0, "memória,\nbarramento\nou crossbar", ha="center", va="center",
        fontsize=6.8, color=TXT2)
for y in linhas_y:
    seta(xe + we, y + 0.39, xc, y + 0.39, cor=TXT2)
    seta(xc + wc, y + 0.39, 6.4, y + 0.39, cor=TXT2)

# ---- Portas de saída
xs, ws_ = 6.4, 3.5
sub_s = ["Fila de saída\n(buffer e\ndescarte)", "Escalona-\ndor", "Processam.\nde enlace", "Terminação\nde linha"]
for j, y in enumerate(linhas_y):
    caixa(xs, y, ws_, h_porta, "", AQUA_C, AQUA, lw=1.1)
    ax.text(xs + 0.08, y + h_porta - 0.1, f"Porta de saída {j}", fontsize=7, color=AQUA,
            fontweight="bold", va="top")
    w = 0.78
    for k, t in enumerate(sub_s):
        x = xs + 0.1 + k * (w + 0.06)
        caixa(x, y + 0.1, w, 0.58, t, "white", AQUA, fs=6.2, raio=0.04, lw=0.8)
    seta(xs + ws_, y + 0.52, 10.1, y + 0.52)
    caixa(10.1, y + 0.27, 0.9, 0.5, f"Destino {j}", CINZA_C, "#9a9a9a", fs=7)

# ---- Processador de roteamento (plano de controle)
caixa(3.6, 4.72, 3.8, 0.62, "Processador de roteamento\ntabela de roteamento  →  tabela de encaminhamento",
      "white", TXT2, fs=7, lw=1.0)
ax.text(7.55, 5.03, "plano de controle", fontsize=7, color=TXT2, style="italic", va="center")
ax.text(7.55, 4.47, "plano de dados", fontsize=7, color=TXT2, style="italic", va="center")
ax.plot([0.05, 11.0], [4.6, 4.6], color="#bdbdbd", lw=0.8, ls=(0, (3, 3)))
# cópia da tabela para as portas de entrada (caixa "Consulta" da porta 0)
x_lpm = xe + 0.1 + 2 * (0.78 + 0.06) + 0.39
seta(3.85, 4.72, x_lpm, linhas_y[0] + 0.68, cor=TXT2, ls=(0, (3, 2)), lw=0.9)
ax.text(1.0, 5.06, "cópia da tabela de encaminhamento\nem cada porta de entrada", fontsize=6.5,
        color=TXT2, va="center")
import os
fig.savefig(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fig_arquitetura.png"), dpi=220, bbox_inches="tight",
            facecolor="white")
print("ok")
