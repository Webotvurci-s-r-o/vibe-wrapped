---
title: "Claude Wrapped: rok s AI v číslech, bez posílání dat ven"
slug: claude-wrapped
date: 2026-12-08
excerpt: "Spotify má Wrapped, Claude zatím ne. Ukážeme, jak si za pět minut vygenerovat vlastní roční přehled práce s Claude Code, claude.ai a GitHubem – lokálně, bez nahrávání dat na cizí server. Nástroj je open source a výstup je připravený na LinkedIn."
metaTitle: "Claude Wrapped: roční přehled práce s AI lokálně a zdarma"
metaDescription: "Jak si vygenerovat vlastní Claude Wrapped z Claude Code, claude.ai a GitHubu. Open source, běží jen na vašem počítači, výstup jako karty na LinkedIn."
relatedService: /sluzby/ai-na-miru-pro-vas-byznys/ai-skoleni-a-konzultace/
ctaTitle: "Chcete, aby AI ve vašem týmu dělala víc práce?"
ctaText: "Na AI školení ukážeme, jak s Claude Code a MCP konektory pracujeme my: od orchestrace agentů po napojení na Shoptet, Freelo nebo Google Workspace. Začít můžete hodinovou konzultací za 2 500 Kč bez DPH."
---

**Krátce:** Pustili jsme jako open source nástroj [vibe-wrapped](https://github.com/Webotvurci-s-r-o/vibe-wrapped), který z logů Claude Code, exportu z claude.ai a vašeho GitHubu vyrobí roční přehled ve stylu Spotify Wrapped. Je to jeden soubor v Pythonu bez závislostí, **nic nenahrává na žádný server** a umí verzi pro sdílení, ze které zmizí názvy projektů a klientů. Na konci článku je hotový prompt pro Claude Code, který to celé udělá za vás.

## Proč ne hotové „wrapped“ pluginy

Na konci roku se objevilo několik pluginů pro Claude Code, které slibují roční přehled jedním příkazem. Než jsme jeden nainstalovali, nechali jsme Claude projít jeho kód. Výsledek:

- Plugin nechá Claude přečíst **všechny vaše přepisy konverzací** a spočítat statistiky. To stojí hodně tokenů a Claude u toho čte i staré e-maily, tikety a webové stránky, se kterými kdy pracoval.
- Výsledek se odešle na server autora a uloží na 90 dní pod veřejný odkaz.
- Mezi odesílanými „anonymními“ daty jsou názvy všech nástrojů, které používáte. U nás by z nich bylo vidět, jaké interní systémy a konektory máme (třeba nástroj na zakládání smluv v našem interním systému).

Nic z toho není zlý úmysl, jen to pro firemní použití není to pravé. Tak jsme si napsali vlastní.

## Co přehled ukáže

Karty mají rozměr 1080 × 1350 px, tedy přesně na LinkedIn nebo Instagram:

1. **Úvod** – počet promptů a aktivních dní.
2. **Celkově** – kolik by vaše práce v Claude Code stála přes API, nejdelší série dní v řadě, commity a zpracované tokeny.
3. **Kalendář** – heatmapa celého roku (Claude + GitHub dohromady).
4. **Rytmus** – v kolik hodin a které dny v týdnu pracujete nejvíc.
5. **Claude Code** – sessions, řádky kódu, které napsal Claude, commity, spuštění subagenti, hodiny „přemýšlení“ modelu, nejpoužívanější nástroje a API hodnota.
6. **GitHub** – commity, pull requesty, review, řádky v PR a růst po měsících.
7. **claude.ai** – konverzace, artefakty, projekty, nejpoužívanější konektory.
8. **Projekty** – kde jste trávili čas (jen v soukromé verzi).
9. **Váš typ** – Dirigent agentů, Shipper, Noční sova, Maratonec…

Pro představu, jak vypadal rok 2026 u Tomáše: Claude Code odvedl práci za **46 999 $** v cenách API, zpracoval 126,8 miliardy tokenů a napsal 1,6 milionu řádků kódu. Na GitHubu z toho je 18 264 commitů, z nich 14 039 udělal Claude, a 61 dní práce v řadě.

## Jak na to krok za krokem

### 1. Stáhněte si nástroj

Potřebujete Python 3.10 nebo novější (na Macu ho máte s Xcode nástroji nebo přes Homebrew).

```bash
git clone https://github.com/Webotvurci-s-r-o/vibe-wrapped
cd vibe-wrapped
```

Kód je jeden soubor `wrapped.py`. Pokud mu nechcete věřit naslepo, dejte ho Claude ke kontrole: „Projdi wrapped.py a řekni mi, jestli někam posílá data.“

### 2. Volitelně: export z claude.ai

Pokud používáte i claude.ai (web nebo desktopovou aplikaci), požádejte o export: **Nastavení → Soukromí → Exportovat data**. Za pár minut přijde e-mail s odkazy ke stažení. Odkazy fungují jen v přihlášeném prohlížeči a po prvním použití přestanou platit, takže stáhněte všechny ZIPy najednou do jedné složky.

### 3. Volitelně: GitHub

Statistiky z GitHubu nástroj bere přes oficiální [GitHub CLI](https://cli.github.com/). Pokud ho máte přihlášený (`gh auth login`), stačí přidat přepínač `--github`. Započítají se i soukromé repozitáře, ke kterým máte přístup.

### 4. Vygenerujte přehled

```bash
python3 wrapped.py --name "Jan Novák" --export ~/Downloads/claude-export --github
open out/wrapped-2026.html
```

Pro verzi, kterou chcete sdílet, přidejte `--public`. Z karet zmizí názvy projektů a repozitářů a interní konektory se sloučí do položky „ostatní“:

```bash
python3 wrapped.py --name "Jan Novák" --export ~/Downloads/claude-export --github --public
```

### 5. Volitelně: vlastní vzhled

Přepínač `--theme` obleče karty do vašich barev, písma a loga. Téma je složka se souborem `theme.css`; fonty a obrázky, na které odkazuje, se vloží přímo do stránky, takže pořád nic nestahuje z internetu. Jako vzor slouží téma `webotvurci` v repozitáři – karty pak vypadají jako tenhle web:

```bash
python3 wrapped.py --name "Jan Novák" --github --public --theme webotvurci
```

### 6. Karty jako obrázky

S přepínačem `--png` uloží nástroj každou kartu jako samostatný PNG (potřebuje `pip install playwright` a `playwright install chromium`). Bez toho stačí stránku otevřít v Chromu, v nástrojích pro vývojáře kliknout pravým na kartu a zvolit **Capture node screenshot**.

## Hotový prompt pro Claude Code

Nechcete nic psát do terminálu? Zkopírujte tohle do Claude Code:

> Chci si vygenerovat roční přehled práce s Claude pomocí open source nástroje https://github.com/Webotvurci-s-r-o/vibe-wrapped.
> 1. Naklonuj repo do `~/vibe-wrapped` a projdi `wrapped.py`. Potvrď mi, že nikam neposílá data (kromě volání GitHub API přes moje `gh`).
> 2. Zjisti, jestli mám přihlášené `gh`. Když ano, přidej `--github`.
> 3. Zeptej se mě, jestli mám export z claude.ai a kde leží. Když ano, přidej `--export <složka>`.
> 4. Spusť `python3 wrapped.py --name "<moje jméno>"` s těmi přepínači, potom ještě jednou s `--public`.
> 5. Otevři obě HTML stránky a shrň mi hlavní čísla. U veřejné verze zkontroluj, že na ní nejsou názvy mých projektů, klientů ani interních nástrojů.

## Na co si dát pozor

- **Claude Code maže staré logy.** Ve výchozím nastavení drží přepisy jen 30 dní. Nástroj proto chybějící měsíce dopočítá: z posledních týdnů zjistí, kolik toho na jeden pracovní den uděláte, a podle vaší aktivity na GitHubu a v claude.ai to rozpočítá na dny od prvního spuštění Claude Code, s intenzitou postupně rostoucí k dnešku. Commity a řádky kódu dopočítá podle vašich commitů. Ať máte příští rok všechno změřené, nastavte v `~/.claude/settings.json` hodnotu `"cleanupPeriodDays": 400`.
- **Víc počítačů.** Každý počítač má vlastní logy. Nástroj umí sesbírat čísla z druhého počítače přes SSH a sloučit je – postup je v [README](https://github.com/Webotvurci-s-r-o/vibe-wrapped#more-machines).
- **Tokeny vypadají obrovsky.** Počítají se do nich i čtení z cache, takže miliardy jsou u aktivního uživatele normální.
- **API hodnota není to, co platíte.** Je to cena, kterou byste zaplatili za stejné tokeny přes API. S předplatným Claude Max platíte paušál.
- **Před sdílením karty projděte.** Verze `--public` skryje názvy projektů a interních konektorů, ale jméno na kartách a celková čísla jsou vaše rozhodnutí.

## Shrnutí

Roční přehled práce s AI je zábava, ale taky dobrá zpětná vazba: kdy pracujete nejvíc, kolik práce za vás udělali agenti a jak rychle se změnil váš způsob práce. Nástroj [vibe-wrapped](https://github.com/Webotvurci-s-r-o/vibe-wrapped) je zdarma pod licencí MIT. Pokud najdete chybu nebo chcete přidat kartu, pošlete pull request.
