"""Build the bundled catalog of Czech RSS feeds and podcasts (data/czech_feeds.json).

Every feed in the catalog was downloaded and parsed by this script: nothing is listed
that did not answer with a valid feed. Sources:

1. A hand-made list of Czech websites (SITES below): feeds are discovered on the home page
   (<link rel="alternate">), from common feed paths, and from known section feeds.
2. Czech podcasts from the Apple Podcasts charts for the Czech store (all genres), kept
   only when the podcast is in Czech.
3. Podcasts of Czech Radio (Český rozhlas, api.mujrozhlas.cz).

Run:  .venv\\Scripts\\python tools\\build_czech_catalog.py  [--workers 24] [--limit-sites N]
The script only reads public pages; site-login cookies are never sent.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import json
import os
import re
import sys
import threading
import time
from urllib.parse import urljoin, urlsplit, urlunsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import feedparser  # noqa: E402
from bs4 import BeautifulSoup  # noqa: E402

from core import utils  # noqa: E402

OUT_FILE = os.path.join(ROOT, "data", "czech_feeds.json")
TIMEOUT = 15

# Category names are Czech: the catalog is a Czech catalog.
NEWS = "Zpravodajství"
REGION = "Regionální zprávy"
ECON = "Ekonomika a byznys"
TECH = "Technologie a IT"
SCIENCE = "Věda a vzdělávání"
CULTURE = "Kultura"
FILM = "Film a seriály"
MUSIC = "Hudba"
BOOKS = "Knihy a literatura"
SPORT = "Sport"
AUTO = "Auto-moto a doprava"
GAMES = "Hry"
LIFE = "Životní styl a zdraví"
FAMILY = "Rodina a děti"
FOOD = "Jídlo a recepty"
TRAVEL = "Cestování a outdoor"
HOME = "Bydlení a zahrada"
NATURE = "Příroda a ekologie"
OPINION = "Názory, komentáře a blogy"
MEDIA = "Média a marketing"
GOV = "Úřady a instituce"
UNI = "Univerzity a výzkum"
RELIGION = "Víra a náboženství"
FUN = "Zábava a humor"

# (category, home page or feed URL, extra feed URLs to try)
SITES: list[tuple] = [
    # ---------------------------------------------------------------- national news
    (NEWS, "https://ct24.ceskatelevize.cz/", [
        "https://ct24.ceskatelevize.cz/rss/hlavni-zpravy", "https://ct24.ceskatelevize.cz/rss/domaci",
        "https://ct24.ceskatelevize.cz/rss/svet", "https://ct24.ceskatelevize.cz/rss/ekonomika",
        "https://ct24.ceskatelevize.cz/rss/kultura", "https://ct24.ceskatelevize.cz/rss/regiony",
        "https://ct24.ceskatelevize.cz/rss/veda", "https://ct24.ceskatelevize.cz/rss/tema",
        "https://sport.ceskatelevize.cz/rss"]),
    (NEWS, "https://www.irozhlas.cz/", [
        "https://www.irozhlas.cz/rss/irozhlas", "https://www.irozhlas.cz/rss/irozhlas/section/zpravy-domov",
        "https://www.irozhlas.cz/rss/irozhlas/section/zpravy-svet", "https://www.irozhlas.cz/rss/irozhlas/section/ekonomika",
        "https://www.irozhlas.cz/rss/irozhlas/section/veda-technologie", "https://www.irozhlas.cz/rss/irozhlas/section/kultura",
        "https://www.irozhlas.cz/rss/irozhlas/section/sport", "https://www.irozhlas.cz/rss/irozhlas/section/komentare",
        "https://www.irozhlas.cz/rss/irozhlas/section/zivotni-styl"]),
    (NEWS, "https://www.novinky.cz/", ["https://www.novinky.cz/rss", "https://www.novinky.cz/rss2"]),
    (NEWS, "https://www.seznamzpravy.cz/", ["https://www.seznamzpravy.cz/rss"]),
    (NEWS, "https://www.idnes.cz/", [
        "https://servis.idnes.cz/rss.aspx?c=" + c for c in (
            "zpravodaj", "domaci", "zahranicni", "krimi", "ekonomikah", "finance", "sport", "fotbal", "hokej",
            "kultura", "technet", "mobil", "auto", "bydleni", "cestovani", "ona", "zdravi", "hobby", "revue",
            "xman", "hry", "onadnes", "brno", "praha", "ostrava", "plzen", "olomouc", "budejovice", "hradec",
            "liberec", "pardubice", "usti", "vary", "jihlava", "zlin", "kraje")]),
    (NEWS, "https://www.lidovky.cz/", [
        "https://servis.lidovky.cz/rss.aspx?c=" + c for c in (
            "ln_lidovky", "ln_domov", "ln_zahranici", "ln_ekonomika", "ln_kultura", "ln_sport", "ln_nazory",
            "ln_veda", "ln_relax", "ln_orientace")]),
    (NEWS, "https://www.aktualne.cz/", [
        "https://www.aktualne.cz/rss/", "https://www.aktualne.cz/rss/domaci/", "https://www.aktualne.cz/rss/zahranici/",
        "https://www.aktualne.cz/rss/ekonomika/", "https://www.aktualne.cz/rss/kultura/", "https://sport.aktualne.cz/rss/",
        "https://zpravy.aktualne.cz/rss/", "https://magazin.aktualne.cz/rss/", "https://nazory.aktualne.cz/rss/"]),
    (NEWS, "https://www.denik.cz/", ["https://www.denik.cz/rss/zpravy.html", "https://www.denik.cz/rss/all.html"]),
    (NEWS, "https://www.blesk.cz/", ["https://www.blesk.cz/rss"]),
    (NEWS, "https://hn.cz/", ["https://servis.ihned.cz/rss/", "https://hn.cz/?m=rss", "https://domaci.hn.cz/?m=rss",
                              "https://zahranicni.hn.cz/?m=rss", "https://byznys.hn.cz/?m=rss", "https://archiv.hn.cz/?m=rss"]),
    (NEWS, "https://echo24.cz/", ["https://echo24.cz/rss/s", "https://echo24.cz/rss"]),
    (NEWS, "https://denikn.cz/", ["https://denikn.cz/feed/"]),
    (NEWS, "https://www.respekt.cz/", ["https://www.respekt.cz/api/rss"]),
    (NEWS, "https://www.reflex.cz/", ["https://www.reflex.cz/rss"]),
    (NEWS, "https://www.tyden.cz/", ["https://www.tyden.cz/rss/rss.php"]),
    (NEWS, "https://www.expres.cz/", ["https://servis.expres.cz/rss.aspx?c=expres"]),
    (NEWS, "https://www.info.cz/", ["https://www.info.cz/rss"]),
    (NEWS, "https://www.forum24.cz/", ["https://www.forum24.cz/feed/"]),
    (NEWS, "https://www.ceskenoviny.cz/", ["https://www.ceskenoviny.cz/sluzby/rss/zpravy.php",
                                         "https://www.ceskenoviny.cz/sluzby/rss/cr.php",
                                         "https://www.ceskenoviny.cz/sluzby/rss/svet.php",
                                         "https://www.ceskenoviny.cz/sluzby/rss/ekonomika.php",
                                         "https://www.ceskenoviny.cz/sluzby/rss/kultura.php",
                                         "https://www.ceskenoviny.cz/sluzby/rss/sport.php"]),
    (NEWS, "https://tn.nova.cz/", ["https://tn.nova.cz/rss"]),
    (NEWS, "https://cnn.iprima.cz/", ["https://cnn.iprima.cz/rss"]),
    (NEWS, "https://www.eurozpravy.cz/", ["https://www.eurozpravy.cz/rss/"]),
    (NEWS, "https://denikreferendum.cz/", ["https://denikreferendum.cz/rss.xml"]),
    (NEWS, "https://a2larm.cz/", ["https://a2larm.cz/feed/"]),
    (NEWS, "https://hlidacipes.org/", ["https://hlidacipes.org/feed/"]),
    (NEWS, "https://www.investigace.cz/", ["https://www.investigace.cz/feed/"]),
    (NEWS, "https://euractiv.cz/", ["https://euractiv.cz/feed/"]),
    (NEWS, "https://www.voxpot.cz/", ["https://www.voxpot.cz/feed/"]),
    (NEWS, "https://www.newstream.cz/", ["https://www.newstream.cz/rss"]),
    (NEWS, "https://www.extra.cz/", ["https://www.extra.cz/rss"]),
    (NEWS, "https://www.ahaonline.cz/", ["https://www.ahaonline.cz/rss"]),
    (NEWS, "https://www.e15.cz/", ["https://www.e15.cz/rss"]),
    (NEWS, "https://www.krajskelisty.cz/", []),
    (NEWS, "https://www.zpravy.cz/", []),
    (NEWS, "https://www.mediar.cz/", []),
    (NEWS, "https://www.denikalarm.cz/", []),
    (NEWS, "https://www.svobodneforum.cz/", []),
    (NEWS, "https://www.ceskatelevize.cz/", []),
    (NEWS, "https://www.rozhlas.cz/", []),
    (NEWS, "https://radiozurnal.rozhlas.cz/", []),
    (NEWS, "https://plus.rozhlas.cz/", []),
    (NEWS, "https://www.ceskydenik.cz/", []),
    (NEWS, "https://www.pravo.cz/", []),
    (NEWS, "https://www.dotyk.cz/", []),
    (NEWS, "https://www.prahain.cz/", []),
    (NEWS, "https://www.kurzy.cz/zpravy/", []),
    # ---------------------------------------------------------------- regional
    *[(REGION, f"https://{d}.denik.cz/", [f"https://{d}.denik.cz/rss/zpravy.html"]) for d in (
        "prazsky", "brnensky", "moravskoslezsky", "plzensky", "jihocesky", "ustecky", "liberecky", "kralovehradecky",
        "pardubicky", "vysocina", "olomoucky", "zlinsky", "karlovarsky", "stredocesky", "jihomoravsky",
        "ostravsky", "kladensky", "mlada-boleslav", "budejovicky", "taborsky", "pisecky", "strakonicky",
        "jindrichohradecky", "klatovsky", "chebsky", "sokolovsky", "chomutovsky", "mostecky", "teplicky",
        "decinsky", "litomericky", "lounsky", "jablonecky", "ceskolipsky", "trutnovsky", "nachodsky", "jicinsky",
        "rychnovsky", "chrudimsky", "svitavsky", "orlicky", "jihlavsky", "trebicsky", "zdarsky", "pelhrimovsky",
        "havlickobrodsky", "prostejovsky", "prerovsky", "sumpersky", "jesenicky", "kromerizsky", "uherskohradistsky",
        "valassky", "vsetinsky", "breclavsky", "hodoninsky", "vyskovsky", "znojemsky", "blansky", "opavsky",
        "karvinsky", "frydecko-mistecky", "novojicinsky", "bruntalsky", "berounsky", "benesovsky", "kolinsky",
        "kutnohorsky", "melnicky", "nymbursky", "pribramsky", "rakovnicky", "rokycansky", "domazlicky",
        "tachovsky")],
    (REGION, "https://www.brnozije.cz/", []),
    (REGION, "https://www.brnenskadrbna.cz/", []),
    (REGION, "https://www.plzenskadrbna.cz/", []),
    (REGION, "https://www.jihoceskadrbna.cz/", []),
    (REGION, "https://www.ustecka.drbna.cz/", []),
    (REGION, "https://www.olomouckadrbna.cz/", []),
    (REGION, "https://www.zlinskadrbna.cz/", []),
    (REGION, "https://www.karlovarskadrbna.cz/", []),
    (REGION, "https://www.liberecka.drbna.cz/", []),
    (REGION, "https://www.ostravan.cz/", []),
    (REGION, "https://www.ostravskadrbna.cz/", []),
    (REGION, "https://www.prahain.cz/", []),
    (REGION, "https://www.metro.cz/", []),
    (REGION, "https://www.praha.eu/", []),
    (REGION, "https://www.brno.cz/", []),
    (REGION, "https://www.ostrava.cz/", []),
    (REGION, "https://www.plzen.eu/", []),
    (REGION, "https://www.olomouc.eu/", []),
    (REGION, "https://www.liberec.cz/", []),
    (REGION, "https://www.c-budejovice.cz/", []),
    (REGION, "https://www.hradeckralove.org/", []),
    (REGION, "https://www.pardubice.eu/", []),
    (REGION, "https://www.zlin.eu/", []),
    (REGION, "https://www.jihlava.cz/", []),
    (REGION, "https://www.usti-nad-labem.cz/", []),
    (REGION, "https://www.karlovyvary.cz/", []),
    (REGION, "https://brno.rozhlas.cz/", []),
    (REGION, "https://ostrava.rozhlas.cz/", []),
    (REGION, "https://plzen.rozhlas.cz/", []),
    (REGION, "https://budejovice.rozhlas.cz/", []),
    (REGION, "https://hradec.rozhlas.cz/", []),
    (REGION, "https://liberec.rozhlas.cz/", []),
    (REGION, "https://olomouc.rozhlas.cz/", []),
    (REGION, "https://pardubice.rozhlas.cz/", []),
    (REGION, "https://sever.rozhlas.cz/", []),
    (REGION, "https://vary.rozhlas.cz/", []),
    (REGION, "https://vysocina.rozhlas.cz/", []),
    (REGION, "https://zlin.rozhlas.cz/", []),
    (REGION, "https://region.rozhlas.cz/", []),
    (REGION, "https://www.zlin.cz/", []),
    (REGION, "https://www.ceskolipsky.denik.cz/", []),
    (REGION, "https://www.mestskenoviny.cz/", []),
    (REGION, "https://www.jihlavske-listy.cz/", []),
    (REGION, "https://www.cbsport.cz/", []),
    (REGION, "https://www.nasregion.cz/", []),
    (REGION, "https://www.regionalninovinky.cz/", []),
    (REGION, "https://www.boleslavsky.denik.cz/", []),
    (REGION, "https://www.zdopravy.cz/", []),
    (REGION, "https://www.ipribram.cz/", []),
    (REGION, "https://www.mistnikultura.cz/", []),
    (REGION, "https://www.tydeniky.cz/", []),
    (REGION, "https://www.kladenskelisty.cz/", []),
    (REGION, "https://www.chomutovskedeniky.cz/", []),
    # ---------------------------------------------------------------- economy
    (ECON, "https://www.e15.cz/", []),
    (ECON, "https://www.penize.cz/", ["https://www.penize.cz/rss"]),
    (ECON, "https://www.mesec.cz/", ["https://www.mesec.cz/rss/clanky/", "https://www.mesec.cz/rss/zpravicky/"]),
    (ECON, "https://www.podnikatel.cz/", ["https://www.podnikatel.cz/rss/clanky/", "https://www.podnikatel.cz/rss/zpravicky/"]),
    (ECON, "https://www.kurzy.cz/", ["https://www.kurzy.cz/zpravy/util/forext.dat?type=rss"]),
    (ECON, "https://www.patria.cz/", ["https://www.patria.cz/rss/zpravy.html"]),
    (ECON, "https://www.roklen24.cz/", []),
    (ECON, "https://www.investicniweb.cz/", []),
    (ECON, "https://www.euro.cz/", []),
    (ECON, "https://forbes.cz/", ["https://forbes.cz/feed/"]),
    (ECON, "https://www.czechcrunch.cz/", ["https://www.czechcrunch.cz/feed/"]),
    (ECON, "https://www.finance.cz/", []),
    (ECON, "https://ekonom.cz/", []),
    (ECON, "https://www.businessinfo.cz/", []),
    (ECON, "https://www.investujeme.cz/", []),
    (ECON, "https://www.ekonomickydenik.cz/", []),
    (ECON, "https://www.peak.cz/", []),
    (ECON, "https://www.mladypodnikatel.cz/", []),
    (ECON, "https://www.finmag.cz/", []),
    (ECON, "https://www.dtest.cz/", []),
    (ECON, "https://www.spotrebitel.cz/", []),
    (ECON, "https://www.reality.cz/", []),
    (ECON, "https://www.kupi.cz/", []),
    (ECON, "https://www.ucetni-portal.cz/", []),
    (ECON, "https://www.danarionline.cz/", []),
    (ECON, "https://www.businesscenter.cz/", []),
    (ECON, "https://www.byznysnoviny.cz/", []),
    (ECON, "https://www.hrnews.cz/", []),
    (ECON, "https://www.fintag.cz/", []),
    (ECON, "https://www.akcie.cz/", []),
    (ECON, "https://www.fxstreet.cz/", []),
    (ECON, "https://www.kryptomagazin.cz/", []),
    (ECON, "https://www.e-svet.biz/", []),
    (ECON, "https://www.logistika.ihned.cz/", []),
    (ECON, "https://www.vasefinance.cz/", []),
    (ECON, "https://www.chytryhonza.cz/", []),
    (ECON, "https://www.cnb.cz/", ["https://www.cnb.cz/cs/.content/rss/rss_aktuality.xml"]),
    # ---------------------------------------------------------------- tech
    (TECH, "https://www.lupa.cz/", ["https://www.lupa.cz/rss/clanky/", "https://www.lupa.cz/rss/zpravicky/"]),
    (TECH, "https://www.root.cz/", ["https://www.root.cz/rss/clanky/", "https://www.root.cz/rss/zpravicky/"]),
    (TECH, "https://zdrojak.cz/", ["https://zdrojak.cz/rss/clanky/", "https://zdrojak.cz/feed/"]),
    (TECH, "https://www.digizone.cz/", ["https://www.digizone.cz/rss/clanky/", "https://www.digizone.cz/rss/zpravicky/"]),
    (TECH, "https://www.cnews.cz/", ["https://www.cnews.cz/feed/"]),
    (TECH, "https://www.zive.cz/", ["https://www.zive.cz/rss/sc-47/"]),
    (TECH, "https://www.mobilmania.cz/", []),
    (TECH, "https://www.svetandroida.cz/", ["https://www.svetandroida.cz/feed/"]),
    (TECH, "https://www.jablickar.cz/", ["https://www.jablickar.cz/feed/"]),
    (TECH, "https://www.letemsvetemapplem.eu/", ["https://www.letemsvetemapplem.eu/feed/"]),
    (TECH, "https://www.mobilenet.cz/", []),
    (TECH, "https://www.mobilizujeme.cz/", []),
    (TECH, "https://www.smartmania.cz/", []),
    (TECH, "https://www.technet.cz/", []),
    (TECH, "https://pctuning.cz/", []),
    (TECH, "https://www.cdr.cz/", ["https://www.cdr.cz/rss.xml"]),
    (TECH, "https://www.extrahardware.cz/", []),
    (TECH, "https://diit.cz/", ["https://diit.cz/rss.xml"]),
    (TECH, "https://www.abclinuxu.cz/", ["https://www.abclinuxu.cz/auto/zpravicky.rss", "https://www.abclinuxu.cz/auto/abc.rss"]),
    (TECH, "https://www.linuxexpres.cz/", []),
    (TECH, "https://www.computerworld.cz/", []),
    (TECH, "https://www.cio.cz/", []),
    (TECH, "https://www.securityworld.cz/", []),
    (TECH, "https://www.itbiz.cz/", []),
    (TECH, "https://www.chip.cz/", []),
    (TECH, "https://www.dotekomanie.cz/", ["https://www.dotekomanie.cz/feed/"]),
    (TECH, "https://www.fdrive.cz/", []),
    (TECH, "https://www.itnetwork.cz/", []),
    (TECH, "https://www.nukib.cz/", []),
    (TECH, "https://www.dsl.cz/", []),
    (TECH, "https://www.tyinternety.cz/", ["https://www.tyinternety.cz/feed/"]),
    (TECH, "https://www.connect.cz/", []),
    (TECH, "https://www.svethardware.cz/", []),
    (TECH, "https://www.notebook-center.cz/", []),
    (TECH, "https://www.itmix.cz/", []),
    (TECH, "https://www.lupa.cz/", []),
    (TECH, "https://www.sklad-it.cz/", []),
    (TECH, "https://www.ictmanazer.cz/", []),
    (TECH, "https://www.systemonline.cz/", []),
    (TECH, "https://www.channelworld.cz/", []),
    (TECH, "https://www.antivirovecentrum.cz/", []),
    (TECH, "https://www.mujandroid.cz/", []),
    (TECH, "https://www.androidmania.cz/", []),
    (TECH, "https://www.appleking.cz/", []),
    (TECH, "https://www.iphonecz.cz/", []),
    (TECH, "https://www.svetmobilne.cz/", []),
    (TECH, "https://www.mobilni-telefony.cz/", []),
    (TECH, "https://www.czc.cz/", []),
    (TECH, "https://www.alza.cz/", []),
    (TECH, "https://www.programujte.com/", []),
    (TECH, "https://blog.root.cz/", []),
    (TECH, "https://www.linuxdays.cz/", []),
    (TECH, "https://www.openmagazin.cz/", []),
    (TECH, "https://www.fit.cvut.cz/", []),
    (TECH, "https://blog.seznam.cz/", []),
    (TECH, "https://www.vitalia.cz/", []),
    (TECH, "https://www.tzb-info.cz/", []),
    (TECH, "https://www.mobilmania.cz/", []),
    (TECH, "https://www.elektrickevozy.cz/", []),
    (TECH, "https://www.oaza.cz/", []),
    # ---------------------------------------------------------------- science, education
    (SCIENCE, "https://www.osel.cz/", ["https://www.osel.cz/rss/rss.php"]),
    (SCIENCE, "https://vesmir.cz/", []),
    (SCIENCE, "https://www.vedavyzkum.cz/", []),
    (SCIENCE, "https://www.avcr.cz/", []),
    (SCIENCE, "https://www.astro.cz/", ["https://www.astro.cz/rss.xml"]),
    (SCIENCE, "https://www.kosmonautix.cz/", ["https://www.kosmonautix.cz/feed/"]),
    (SCIENCE, "https://www.21stoleti.cz/", []),
    (SCIENCE, "https://vtm.zive.cz/", []),
    (SCIENCE, "https://www.scienceworld.cz/", []),
    (SCIENCE, "https://www.techmania.cz/", []),
    (SCIENCE, "https://www.sciencemag.cz/", []),
    (SCIENCE, "https://www.vedaprovsechny.cz/", []),
    (SCIENCE, "https://www.idealni.cz/", []),
    (SCIENCE, "https://www.czso.cz/", []),
    (SCIENCE, "https://www.msmt.cz/", []),
    (SCIENCE, "https://www.ceskaskola.cz/", ["https://www.ceskaskola.cz/feeds/posts/default"]),
    (SCIENCE, "https://www.eduzin.cz/", []),
    (SCIENCE, "https://www.rvp.cz/", []),
    (SCIENCE, "https://clanky.rvp.cz/", []),
    (SCIENCE, "https://www.universitas.cz/", []),
    (SCIENCE, "https://www.historie.cz/", []),
    (SCIENCE, "https://www.nedd.cz/", []),
    (SCIENCE, "https://www.e-historie.cz/", []),
    (SCIENCE, "https://www.valka.cz/", []),
    (SCIENCE, "https://www.archeologie.cz/", []),
    (SCIENCE, "https://www.hvezdarna.cz/", []),
    (SCIENCE, "https://www.planetum.cz/", []),
    (SCIENCE, "https://www.matfyz.cz/", []),
    (SCIENCE, "https://www.priroda.cz/", []),
    (SCIENCE, "https://www.gate2biotech.cz/", []),
    (SCIENCE, "https://www.ceitec.cz/", []),
    (SCIENCE, "https://www.otevrenaveda.cz/", []),
    (SCIENCE, "https://www.jcmm.cz/", []),
    (SCIENCE, "https://www.idnes.cz/technet/veda", []),
    (SCIENCE, "https://www.wikiskripta.eu/", []),
    (SCIENCE, "https://www.czechmed.cz/", []),
    # ---------------------------------------------------------------- universities, research
    *[(UNI, u, []) for u in (
        "https://cuni.cz/", "https://www.muni.cz/", "https://www.cvut.cz/", "https://www.vut.cz/", "https://www.upol.cz/",
        "https://www.vse.cz/", "https://www.zcu.cz/", "https://www.osu.cz/", "https://mendelu.cz/", "https://www.jcu.cz/",
        "https://www.vscht.cz/", "https://www.czu.cz/", "https://www.tul.cz/", "https://www.uhk.cz/", "https://www.upce.cz/",
        "https://www.utb.cz/", "https://www.vsb.cz/", "https://www.ujep.cz/", "https://www.slu.cz/", "https://www.amu.cz/",
        "https://www.jamu.cz/", "https://www.vfu.cz/", "https://www.unob.cz/", "https://www.vspj.cz/", "https://www.vsci.cz/",
        "https://www.fzu.cz/", "https://www.biomed.cas.cz/", "https://www.iocb.cz/", "https://www.ujf.cas.cz/",
        "https://www.ff.cuni.cz/", "https://www.fsv.cuni.cz/", "https://www.lf1.cuni.cz/", "https://www.mff.cuni.cz/",
        "https://www.fi.muni.cz/", "https://www.fit.vut.cz/", "https://www.fel.cvut.cz/", "https://www.ciirc.cvut.cz/",
        "https://www.tacr.cz/", "https://gacr.cz/", "https://www.cesnet.cz/", "https://www.it4i.cz/", "https://www.nkp.cz/",
        "https://www.nm.cz/", "https://www.ngprague.cz/", "https://www.techmuzeum.cz/", "https://www.npu.cz/",
        "https://www.mzm.cz/", "https://www.knihovna.cz/", "https://www.mlp.cz/", "https://www.mzk.cz/",
    )],
    # ---------------------------------------------------------------- culture
    (CULTURE, "https://artalk.cz/", ["https://artalk.cz/feed/"]),
    (CULTURE, "https://www.divadelni-noviny.cz/", []),
    (CULTURE, "https://www.idivadlo.cz/", []),
    (CULTURE, "https://www.i-divadlo.cz/", []),
    (CULTURE, "https://www.operaplus.cz/", ["https://www.operaplus.cz/feed/"]),
    (CULTURE, "https://www.advojka.cz/", []),
    (CULTURE, "https://www.kultura21.cz/", []),
    (CULTURE, "https://www.ceskatelevize.cz/porady/art/", []),
    (CULTURE, "https://vltava.rozhlas.cz/", []),
    (CULTURE, "https://dvojka.rozhlas.cz/", []),
    (CULTURE, "https://wave.rozhlas.cz/", []),
    (CULTURE, "https://www.kudyznudy.cz/", []),
    (CULTURE, "https://www.goout.net/cs/", []),
    (CULTURE, "https://www.kulturniportal.cz/", []),
    (CULTURE, "https://www.kulturio.cz/", []),
    (CULTURE, "https://www.artmap.cz/", []),
    (CULTURE, "https://www.artzona.cz/", []),
    (CULTURE, "https://www.prague.eu/cs", []),
    (CULTURE, "https://www.narodni-divadlo.cz/", []),
    (CULTURE, "https://www.ceskafilharmonie.cz/", []),
    (CULTURE, "https://www.nfa.cz/", []),
    (CULTURE, "https://www.denikn.cz/kultura/", []),
    (CULTURE, "https://www.kulturaplus.cz/", []),
    (CULTURE, "https://www.literarky.cz/", ["https://www.literarky.cz/?format=feed&type=rss"]),
    (CULTURE, "https://www.salon.cz/", []),
    (CULTURE, "https://www.ctenarsky-denik.cz/", []),
    (CULTURE, "https://www.dokrevue.cz/", []),
    (CULTURE, "https://www.artycok.tv/", []),
    (CULTURE, "https://www.art-antiques.cz/", []),
    (CULTURE, "https://www.designmag.cz/", []),
    (CULTURE, "https://www.czechdesign.cz/", []),
    (CULTURE, "https://www.archiweb.cz/", ["https://www.archiweb.cz/rss"]),
    (CULTURE, "https://www.earch.cz/", []),
    (CULTURE, "https://www.stavbaweb.cz/", []),
    (CULTURE, "https://www.photoportal.cz/", []),
    (CULTURE, "https://www.fotoaparat.cz/", []),
    (CULTURE, "https://www.digimanie.cz/", []),
    (CULTURE, "https://www.megapixel.cz/", []),
    # ---------------------------------------------------------------- film and TV
    (FILM, "https://www.kinobox.cz/", []),
    (FILM, "https://www.csfd.cz/", []),
    (FILM, "https://www.filmtoro.cz/", []),
    (FILM, "https://www.moviezone.cz/", []),
    (FILM, "https://www.serialzone.cz/", []),
    (FILM, "https://www.fdb.cz/", []),
    (FILM, "https://www.cinepur.cz/", []),
    (FILM, "https://25fps.cz/", ["https://25fps.cz/feed/"]),
    (FILM, "https://www.filmovyprehled.cz/", []),
    (FILM, "https://www.kinema.sk/", []),
    (FILM, "https://www.cinema.cz/", []),
    (FILM, "https://www.totalfilm.cz/", []),
    (FILM, "https://www.dokument.cz/", []),
    (FILM, "https://www.dafilms.cz/", []),
    (FILM, "https://www.kviff.com/cs/", []),
    (FILM, "https://www.dokument-festival.cz/", []),
    (FILM, "https://www.iprima.cz/", []),
    (FILM, "https://www.televizniprogram.cz/", []),
    (FILM, "https://www.tvprogram.cz/", []),
    (FILM, "https://www.parabola.cz/", []),
    (FILM, "https://www.mediaguru.cz/", []),
    (FILM, "https://www.filmpub.cz/", []),
    (FILM, "https://www.kinomaniak.cz/", []),
    (FILM, "https://www.cinemaview.cz/", []),
    (FILM, "https://www.netflixer.cz/", []),
    (FILM, "https://www.titulky.com/", []),
    (FILM, "https://www.film-arena.cz/", []),
    (FILM, "https://www.kinokavarna.cz/", []),
    # ---------------------------------------------------------------- music
    (MUSIC, "https://www.musicserver.cz/", ["https://www.musicserver.cz/rss/"]),
    (MUSIC, "https://www.fullmoonzine.cz/", []),
    (MUSIC, "https://www.headliner.cz/", []),
    (MUSIC, "https://www.frontman.cz/", []),
    (MUSIC, "https://www.hisvoice.cz/", []),
    (MUSIC, "https://www.topzine.cz/", ["https://www.topzine.cz/feed"]),
    (MUSIC, "https://www.spark-rockmagazine.cz/", []),
    (MUSIC, "https://www.rockandpop.cz/", []),
    (MUSIC, "https://www.bbarak.cz/", []),
    (MUSIC, "https://www.metalforever.info/", []),
    (MUSIC, "https://www.rockpalace.cz/", []),
    (MUSIC, "https://www.ireport.cz/", []),
    (MUSIC, "https://www.muzikus.cz/", []),
    (MUSIC, "https://www.hudebnirozhledy.cz/", []),
    (MUSIC, "https://www.rozhlas.cz/hudba", []),
    (MUSIC, "https://www.radio1.cz/", []),
    (MUSIC, "https://www.evropa2.cz/", []),
    (MUSIC, "https://www.frekvence1.cz/", []),
    (MUSIC, "https://www.impuls.cz/", []),
    (MUSIC, "https://www.radiobeat.cz/", []),
    (MUSIC, "https://www.rockzone.cz/", []),
    (MUSIC, "https://www.jazzport.cz/", []),
    (MUSIC, "https://www.jazzbook.cz/", []),
    (MUSIC, "https://www.harmonieonline.cz/", []),
    (MUSIC, "https://www.klasikaplus.cz/", []),
    (MUSIC, "https://www.ceskyrozhlas.cz/", []),
    (MUSIC, "https://www.koncertomanie.cz/", []),
    (MUSIC, "https://www.ticketportal.cz/", []),
    (MUSIC, "https://www.coolnet.cz/", []),
    (MUSIC, "https://www.hudebniknihovna.cz/", []),
    # ---------------------------------------------------------------- books
    (BOOKS, "https://www.iliteratura.cz/", ["https://www.iliteratura.cz/rss/"]),
    (BOOKS, "https://www.databazeknih.cz/", []),
    (BOOKS, "https://www.host.cz/", []),
    (BOOKS, "https://www.kosmas.cz/", []),
    (BOOKS, "https://www.knihovnice.cz/", []),
    (BOOKS, "https://www.ctenarska-spolecnost.cz/", []),
    (BOOKS, "https://www.svetknihy.cz/", []),
    (BOOKS, "https://www.cbdb.cz/", []),
    (BOOKS, "https://www.palmknihy.cz/", []),
    (BOOKS, "https://www.knihomol.cz/", []),
    (BOOKS, "https://www.literarni.cz/", []),
    (BOOKS, "https://www.tvar.cz/", []),
    (BOOKS, "https://www.plav.cz/", []),
    (BOOKS, "https://www.ctenarska-gramotnost.cz/", []),
    (BOOKS, "https://www.sfkp.cz/", []),
    (BOOKS, "https://www.fantasyplanet.cz/", []),
    (BOOKS, "https://www.sarden.cz/", []),
    (BOOKS, "https://www.xb-1.cz/", []),
    (BOOKS, "https://www.literarnidomov.cz/", []),
    (BOOKS, "https://www.dobrovsky.cz/", []),
    (BOOKS, "https://www.luxor.cz/", []),
    (BOOKS, "https://www.audiotekacz.cz/", []),
    (BOOKS, "https://www.audioteka.com/cz/", []),
    # ---------------------------------------------------------------- sport
    (SPORT, "https://isport.blesk.cz/", ["https://isport.blesk.cz/rss"]),
    (SPORT, "https://www.sport.cz/", ["https://www.sport.cz/rss"]),
    (SPORT, "https://www.eurofotbal.cz/", []),
    (SPORT, "https://www.hokej.cz/", []),
    (SPORT, "https://www.fotbal.cz/", []),
    (SPORT, "https://www.efotbal.cz/", []),
    (SPORT, "https://www.sportovninoviny.cz/", []),
    (SPORT, "https://www.tenisovysvet.cz/", []),
    (SPORT, "https://www.tenisportal.cz/", []),
    (SPORT, "https://www.f1sport.cz/", []),
    (SPORT, "https://www.f1online.sk/", []),
    (SPORT, "https://www.motorkari.cz/", []),
    (SPORT, "https://www.cyklistika.cz/", []),
    (SPORT, "https://www.cyklistikakrkonose.cz/", []),
    (SPORT, "https://www.olympijskytym.cz/", []),
    (SPORT, "https://www.basketbal.cz/", []),
    (SPORT, "https://www.cvf.cz/", []),
    (SPORT, "https://www.behej.com/", []),
    (SPORT, "https://www.svetbehu.cz/", []),
    (SPORT, "https://www.runczech.com/cs/", []),
    (SPORT, "https://www.snow.cz/", []),
    (SPORT, "https://www.lezec.cz/", []),
    (SPORT, "https://www.horolezeckametodika.cz/", []),
    (SPORT, "https://www.hokejportal.cz/", []),
    (SPORT, "https://www.sportrevue.cz/", []),
    (SPORT, "https://www.ceskyflorbal.cz/", []),
    (SPORT, "https://www.handball.cz/", []),
    (SPORT, "https://www.atletika.cz/", []),
    (SPORT, "https://www.plavani.cz/", []),
    (SPORT, "https://www.czechcycling.cz/", []),
    (SPORT, "https://www.czechtennis.cz/", []),
    (SPORT, "https://www.lyzovani.cz/", []),
    (SPORT, "https://www.bikeandride.cz/", []),
    (SPORT, "https://www.mtbs.cz/", []),
    (SPORT, "https://www.kolo.cz/", []),
    (SPORT, "https://www.vaseliga.cz/", []),
    (SPORT, "https://www.sportcentral.cz/", []),
    (SPORT, "https://www.esport.cz/", []),
    (SPORT, "https://www.fortuna-liga.cz/", []),
    (SPORT, "https://www.chancliga.cz/", []),
    (SPORT, "https://www.extraliga.cz/", []),
    (SPORT, "https://www.sparta.cz/", []),
    (SPORT, "https://www.slavia.cz/", []),
    (SPORT, "https://www.fcb.cz/", []),
    (SPORT, "https://www.fcviktoria.cz/", []),
    (SPORT, "https://www.hcsparta.cz/", []),
    (SPORT, "https://www.hc-kometa.cz/", []),
    (SPORT, "https://www.hcocelari.cz/", []),
    (SPORT, "https://www.hokejbal.cz/", []),
    (SPORT, "https://www.sachy.cz/", []),
    (SPORT, "https://www.chess.cz/", []),
    (SPORT, "https://www.jachting.info/", []),
    (SPORT, "https://www.raft.cz/", []),
    (SPORT, "https://www.golfdigest.cz/", []),
    (SPORT, "https://www.czechgolf.cz/", []),
    (SPORT, "https://www.mmasport.cz/", []),
    (SPORT, "https://www.oktagonmma.com/cs/", []),
    (SPORT, "https://www.fitness-magazin.cz/", []),
    (SPORT, "https://www.sport.ceskatelevize.cz/", []),
    # ---------------------------------------------------------------- auto, transport
    (AUTO, "https://www.auto.cz/", ["https://www.auto.cz/rss"]),
    (AUTO, "https://www.autoforum.cz/", []),
    (AUTO, "https://www.autorevue.cz/", []),
    (AUTO, "https://www.garaz.cz/", []),
    (AUTO, "https://www.autoweb.cz/", []),
    (AUTO, "https://www.zdopravy.cz/", ["https://zdopravy.cz/feed/"]),
    (AUTO, "https://www.hybrid.cz/", ["https://www.hybrid.cz/rss.xml"]),
    (AUTO, "https://www.elektrickevozy.cz/", []),
    (AUTO, "https://www.autobible.cz/", []),
    (AUTO, "https://www.autoroad.cz/", []),
    (AUTO, "https://www.motorkar.cz/", []),
    (AUTO, "https://www.motorka.org/", []),
    (AUTO, "https://www.autoplus.cz/", []),
    (AUTO, "https://www.automix.cz/", []),
    (AUTO, "https://www.idnes.cz/auto", []),
    (AUTO, "https://www.novinky.cz/auto", []),
    (AUTO, "https://www.autoprofi.cz/", []),
    (AUTO, "https://www.trucker.cz/", []),
    (AUTO, "https://www.truckmania.cz/", []),
    (AUTO, "https://www.busportal.cz/", []),
    (AUTO, "https://www.vlaky.net/", []),
    (AUTO, "https://www.zelpage.cz/", []),
    (AUTO, "https://www.k-report.net/", []),
    (AUTO, "https://www.cd.cz/", []),
    (AUTO, "https://www.dpp.cz/", []),
    (AUTO, "https://www.idos.cz/", []),
    (AUTO, "https://www.letectvi.cz/", []),
    (AUTO, "https://www.airway.cz/", []),
    (AUTO, "https://www.letadla.cz/", []),
    (AUTO, "https://www.aeroweb.cz/", []),
    (AUTO, "https://www.dopravniinfo.cz/", []),
    (AUTO, "https://www.rsd.cz/", []),
    (AUTO, "https://www.besip.cz/", []),
    (AUTO, "https://www.mdcr.cz/", []),
    (AUTO, "https://www.ceskedrahy.cz/", []),
    (AUTO, "https://www.spravazeleznic.cz/", []),
    (AUTO, "https://www.automobilrevue.cz/", []),
    (AUTO, "https://www.autosalon.tv/", []),
    (AUTO, "https://www.autoescape.cz/", []),
    (AUTO, "https://www.motocykl.cz/", []),
    (AUTO, "https://www.motohouse.cz/", []),
    (AUTO, "https://www.cyklo-kolo.cz/", []),
    # ---------------------------------------------------------------- games
    (GAMES, "https://doupe.zive.cz/", []),
    (GAMES, "https://www.games.cz/", []),
    (GAMES, "https://www.bonusweb.cz/", []),
    (GAMES, "https://www.indian-tv.cz/", []),
    (GAMES, "https://www.hrej.cz/", []),
    (GAMES, "https://www.gamepress.cz/", []),
    (GAMES, "https://www.gamezone.cz/", []),
    (GAMES, "https://www.zatrolene-hry.cz/", []),
    (GAMES, "https://www.deskovehry.info/", []),
    (GAMES, "https://www.alza.cz/hry", []),
    (GAMES, "https://www.vortex.cz/", []),
    (GAMES, "https://www.sector.sk/", []),
    (GAMES, "https://www.gameplay.cz/", []),
    (GAMES, "https://www.gamesite.cz/", []),
    (GAMES, "https://www.playzone.cz/", []),
    (GAMES, "https://www.gamebrothers.cz/", []),
    (GAMES, "https://www.rpgforum.cz/", []),
    (GAMES, "https://www.abclinuxu.cz/hry", []),
    (GAMES, "https://www.pcgames.cz/", []),
    (GAMES, "https://www.score.cz/", []),
    (GAMES, "https://www.gamescore.cz/", []),
    (GAMES, "https://www.xboxweb.cz/", []),
    (GAMES, "https://www.playstationmania.cz/", []),
    (GAMES, "https://www.nintendo-world.cz/", []),
    (GAMES, "https://www.czechgamer.com/", []),
    (GAMES, "https://www.gamescom.cz/", []),
    (GAMES, "https://www.esportsmag.cz/", []),
    (GAMES, "https://www.deskovky.cz/", []),
    (GAMES, "https://www.boardgamegeek.cz/", []),
    # ---------------------------------------------------------------- lifestyle, health
    (LIFE, "https://www.vitalia.cz/", ["https://www.vitalia.cz/rss/clanky/"]),
    (LIFE, "https://www.zena-in.cz/", []),
    (LIFE, "https://www.prozeny.cz/", []),
    (LIFE, "https://www.idnes.cz/onadnes", []),
    (LIFE, "https://www.zdravotnickydenik.cz/", ["https://www.zdravotnickydenik.cz/feed/"]),
    (LIFE, "https://www.ulekare.cz/", []),
    (LIFE, "https://zdravi.euro.cz/", []),
    (LIFE, "https://www.fitweb.cz/", []),
    (LIFE, "https://www.kondice.cz/", []),
    (LIFE, "https://www.marianne.cz/", []),
    (LIFE, "https://www.elle.cz/", []),
    (LIFE, "https://www.harpersbazaar.cz/", []),
    (LIFE, "https://www.vogue.cz/", []),
    (LIFE, "https://www.cosmopolitan.cz/", []),
    (LIFE, "https://www.joy.cz/", []),
    (LIFE, "https://www.zenyzenam.cz/", []),
    (LIFE, "https://www.ifitness.cz/", []),
    (LIFE, "https://www.zdravi.cz/", []),
    (LIFE, "https://www.medicina.cz/", []),
    (LIFE, "https://www.zdravezpravy.cz/", []),
    (LIFE, "https://www.tribune.cz/", []),
    (LIFE, "https://www.mediprofi.cz/", []),
    (LIFE, "https://www.zdravotnictvi-medicina.com/", []),
    (LIFE, "https://www.psychologie.cz/", []),
    (LIFE, "https://www.psychologon.cz/", []),
    (LIFE, "https://www.nzip.cz/", []),
    (LIFE, "https://www.szu.cz/", []),
    (LIFE, "https://www.sukl.cz/", []),
    (LIFE, "https://www.mzcr.cz/", []),
    (LIFE, "https://www.mensstyle.cz/", []),
    (LIFE, "https://www.gentleman.cz/", []),
    (LIFE, "https://www.forman.cz/", []),
    (LIFE, "https://www.xman.cz/", []),
    (LIFE, "https://www.blesk.cz/zpravy-celebrity", []),
    (LIFE, "https://www.super.cz/", ["https://www.super.cz/rss"]),
    (LIFE, "https://www.lifee.cz/", []),
    (LIFE, "https://www.tiscali.cz/", []),
    (LIFE, "https://www.zivotvcesku.cz/", []),
    (LIFE, "https://www.senior.cz/", []),
    (LIFE, "https://www.i60.cz/", []),
    (LIFE, "https://www.helpnet.cz/", []),
    (LIFE, "https://www.braillnet.cz/", []),
    (LIFE, "https://www.sons.cz/", []),
    (LIFE, "https://www.blindfriendly.cz/", []),
    (LIFE, "https://www.pestrylife.cz/", []),
    (LIFE, "https://www.tyflocentrum.cz/", []),
    (LIFE, "https://www.tyflonet.cz/", []),
    (LIFE, "https://www.braillnet.cz/", []),
    (LIFE, "https://www.nrzp.cz/", []),
    (LIFE, "https://www.vozickar.com/", []),
    (LIFE, "https://www.ligavozic.cz/", []),
    (LIFE, "https://www.asnep.cz/", []),
    (LIFE, "https://www.unie-nevidomych.cz/", []),
    (LIFE, "https://www.apla.cz/", []),
    (LIFE, "https://www.ceskaasociace.cz/", []),
    (LIFE, "https://www.prolekare.cz/", []),
    (LIFE, "https://www.vasezdravi.cz/", []),
    (LIFE, "https://www.dietologie.cz/", []),
    (LIFE, "https://www.kalorickétabulky.cz/", []),
    (LIFE, "https://www.kaloricketabulky.cz/", []),
    (LIFE, "https://www.jogaportal.cz/", []),
    # ---------------------------------------------------------------- family
    (FAMILY, "https://www.maminka.cz/", []),
    (FAMILY, "https://www.emimino.cz/", []),
    (FAMILY, "https://www.modrykonik.cz/", []),
    (FAMILY, "https://www.rodina.cz/", []),
    (FAMILY, "https://www.rodicovstvi.cz/", []),
    (FAMILY, "https://www.mamaaja.cz/", []),
    (FAMILY, "https://www.babyweb.cz/", []),
    (FAMILY, "https://www.mojerodina.cz/", []),
    (FAMILY, "https://www.deti-a-my.cz/", []),
    (FAMILY, "https://www.rodinne-financni.cz/", []),
    (FAMILY, "https://www.ctdecko.cz/", []),
    (FAMILY, "https://junior.rozhlas.cz/", []),
    (FAMILY, "https://www.abicko.cz/", []),
    (FAMILY, "https://www.mladez.cz/", []),
    (FAMILY, "https://www.tatinek.cz/", []),
    (FAMILY, "https://www.mujskolak.cz/", []),
    (FAMILY, "https://www.skolakov.eu/", []),
    (FAMILY, "https://www.zsamaterska.cz/", []),
    (FAMILY, "https://www.pestounskapece.cz/", []),
    (FAMILY, "https://www.dobryrodic.cz/", []),
    (FAMILY, "https://www.ceskarodina.cz/", []),
    # ---------------------------------------------------------------- food
    (FOOD, "https://www.toprecepty.cz/", []),
    (FOOD, "https://www.apetitonline.cz/", []),
    (FOOD, "https://www.kucharkaprodceru.cz/", ["https://www.kucharkaprodceru.cz/feed/"]),
    (FOOD, "https://www.labuznik.cz/", []),
    (FOOD, "https://www.ireceptar.cz/", []),
    (FOOD, "https://www.recepty.cz/", []),
    (FOOD, "https://www.vareni.cz/", []),
    (FOOD, "https://www.fresh.iprima.cz/", []),
    (FOOD, "https://www.gurmet.cz/", []),
    (FOOD, "https://www.svetchutovky.cz/", []),
    (FOOD, "https://www.mojerecepty.cz/", []),
    (FOOD, "https://www.recepty.eu/", []),
    (FOOD, "https://www.koreni.cz/", []),
    (FOOD, "https://www.chutnefoto.cz/", []),
    (FOOD, "https://www.kucharkaprodceru.cz/", []),
    (FOOD, "https://www.zdravapotravina.cz/", []),
    (FOOD, "https://www.bezlepkovadieta.cz/", []),
    (FOOD, "https://www.veganotic.com/", []),
    (FOOD, "https://www.nasnovyveganskyden.cz/", []),
    (FOOD, "https://www.vinarskyobzor.cz/", []),
    (FOOD, "https://www.vinazmoravy.cz/", []),
    (FOOD, "https://www.pivni.info/", []),
    (FOOD, "https://www.pivnirecenze.cz/", []),
    (FOOD, "https://www.pivovary.info/", []),
    (FOOD, "https://www.kavarny.cz/", []),
    (FOOD, "https://www.foodlab.cz/", []),
    (FOOD, "https://www.mlsnyjazyk.cz/", []),
    (FOOD, "https://www.restu.cz/", []),
    (FOOD, "https://www.gastroinfo.cz/", []),
    (FOOD, "https://www.vimcojim.cz/", []),
    # ---------------------------------------------------------------- travel, outdoor
    (TRAVEL, "https://www.cestujlevne.com/", ["https://www.cestujlevne.com/feed"]),
    (TRAVEL, "https://www.horydoly.cz/", ["https://www.horydoly.cz/rss/"]),
    (TRAVEL, "https://www.cestovatel.cz/", []),
    (TRAVEL, "https://www.zcestovatele.cz/", []),
    (TRAVEL, "https://www.idnes.cz/cestovani", []),
    (TRAVEL, "https://www.planetaexplorer.cz/", []),
    (TRAVEL, "https://www.travelportal.cz/", []),
    (TRAVEL, "https://www.cestovani.cz/", []),
    (TRAVEL, "https://www.e-cestovani.cz/", []),
    (TRAVEL, "https://www.treking.cz/", []),
    (TRAVEL, "https://www.turistika.cz/", []),
    (TRAVEL, "https://www.kct.cz/", []),
    (TRAVEL, "https://www.mapy.cz/", []),
    (TRAVEL, "https://www.ceskehory.cz/", []),
    (TRAVEL, "https://www.krkonose.eu/", []),
    (TRAVEL, "https://www.sumava.eu/", []),
    (TRAVEL, "https://www.npsumava.cz/", []),
    (TRAVEL, "https://www.krnap.cz/", []),
    (TRAVEL, "https://www.npcs.cz/", []),
    (TRAVEL, "https://www.cestovatelsky-magazin.cz/", []),
    (TRAVEL, "https://www.koktejl.cz/", []),
    (TRAVEL, "https://www.nationalgeographic.cz/", []),
    (TRAVEL, "https://www.lonelyplanet.cz/", []),
    (TRAVEL, "https://www.letuska.cz/", []),
    (TRAVEL, "https://www.pelikan.cz/cs/blog", []),
    (TRAVEL, "https://www.invia.cz/", []),
    (TRAVEL, "https://www.mujcestovatelskyblog.cz/", []),
    (TRAVEL, "https://www.batohem.cz/", []),
    (TRAVEL, "https://www.cyklotoulky.cz/", []),
    (TRAVEL, "https://www.cyklistikaprovsechny.cz/", []),
    (TRAVEL, "https://www.vodaci.cz/", []),
    (TRAVEL, "https://www.raft.cz/", []),
    (TRAVEL, "https://www.campingy.cz/", []),
    (TRAVEL, "https://www.kempy.cz/", []),
    (TRAVEL, "https://www.hrady.cz/", []),
    (TRAVEL, "https://www.zamky-hrady.cz/", []),
    (TRAVEL, "https://www.czechtourism.cz/", []),
    (TRAVEL, "https://www.czechtourism.com/cs/", []),
    # ---------------------------------------------------------------- home, garden
    (HOME, "https://www.idnes.cz/bydleni", []),
    (HOME, "https://www.bydlet.cz/", []),
    (HOME, "https://www.estav.cz/", []),
    (HOME, "https://www.tzb-info.cz/", ["https://www.tzb-info.cz/rss/tzb-all.xml"]),
    (HOME, "https://www.nazeleno.cz/", []),
    (HOME, "https://www.zahradaweb.cz/", []),
    (HOME, "https://www.dumazahrada.cz/", []),
    (HOME, "https://www.chatar.cz/", []),
    (HOME, "https://www.kutilhobby.cz/", []),
    (HOME, "https://www.mojezahrada.cz/", []),
    (HOME, "https://www.zahradkar.cz/", []),
    (HOME, "https://www.zahrada.cz/", []),
    (HOME, "https://www.zahradnictvi.cz/", []),
    (HOME, "https://www.prozahradu.cz/", []),
    (HOME, "https://www.uspornebydleni.cz/", []),
    (HOME, "https://www.prestavby.cz/", []),
    (HOME, "https://www.dumabyt.cz/", []),
    (HOME, "https://www.bydleniprokazdeho.cz/", []),
    (HOME, "https://www.living.cz/", []),
    (HOME, "https://www.moderni-byt.cz/", []),
    (HOME, "https://www.stavebnictvi3000.cz/", []),
    (HOME, "https://www.sreality.cz/", []),
    (HOME, "https://www.realitymix.cz/", []),
    (HOME, "https://www.realitni-zpravodaj.cz/", []),
    (HOME, "https://www.hypoindex.cz/", []),
    (HOME, "https://www.hypotecnibanka.cz/", []),
    (HOME, "https://www.energiezive.cz/", []),
    (HOME, "https://www.oenergetice.cz/", ["https://oenergetice.cz/feed/"]),
    (HOME, "https://www.ekobydleni.eu/", []),
    (HOME, "https://www.solarninovinky.cz/", []),
    (HOME, "https://www.vcely.cz/", []),
    (HOME, "https://www.vcelarstvi.cz/", []),
    (HOME, "https://www.chovatelka.cz/", []),
    (HOME, "https://www.chovzvirat.cz/", []),
    (HOME, "https://www.psi-zivot.cz/", []),
    (HOME, "https://www.psimazlicci.cz/", []),
    (HOME, "https://www.kocici-svet.cz/", []),
    (HOME, "https://www.akvarium.cz/", []),
    # ---------------------------------------------------------------- nature
    (NATURE, "https://ekolist.cz/", ["https://ekolist.cz/rss/zpravodajstvi.xml"]),
    (NATURE, "https://www.enviweb.cz/", []),
    (NATURE, "https://www.priroda.cz/", ["https://www.priroda.cz/rss.php"]),
    (NATURE, "https://www.ochranaprirody.cz/", []),
    (NATURE, "https://www.zoopraha.cz/", []),
    (NATURE, "https://www.zoobrno.cz/", []),
    (NATURE, "https://www.zoo-ostrava.cz/", []),
    (NATURE, "https://www.zoozlin.eu/", []),
    (NATURE, "https://www.zooplzen.cz/", []),
    (NATURE, "https://www.zoodvurkralove.cz/", []),
    (NATURE, "https://hnutiduha.cz/", []),
    (NATURE, "https://www.greenpeace.org/czech/", []),
    (NATURE, "https://arnika.org/", []),
    (NATURE, "https://www.birdlife.cz/", []),
    (NATURE, "https://www.csop.cz/", []),
    (NATURE, "https://www.chmi.cz/", []),
    (NATURE, "https://www.in-pocasi.cz/", []),
    (NATURE, "https://www.meteocentrum.cz/", []),
    (NATURE, "https://www.pocasi.cz/", []),
    (NATURE, "https://www.mzp.cz/", []),
    (NATURE, "https://www.nature.cz/", []),
    (NATURE, "https://www.ochranci.cz/", []),
    (NATURE, "https://www.fridaysforfuture.cz/", []),
    (NATURE, "https://www.klimatickakoalice.cz/", []),
    (NATURE, "https://www.faktaoklimatu.cz/", []),
    (NATURE, "https://www.tydenikeko.cz/", []),
    (NATURE, "https://www.veronica.cz/", []),
    (NATURE, "https://www.calla.cz/", []),
    (NATURE, "https://www.ekologickyinstitut.cz/", []),
    (NATURE, "https://www.lesycr.cz/", []),
    (NATURE, "https://www.silvarium.cz/", []),
    (NATURE, "https://www.myslivost.cz/", []),
    (NATURE, "https://www.rybareni.cz/", []),
    (NATURE, "https://www.ceskyrybar.cz/", []),
    (NATURE, "https://www.mrk.cz/", []),
    (NATURE, "https://www.houbareni.cz/", []),
    (NATURE, "https://www.nahuby.sk/", []),
    (NATURE, "https://www.biolib.cz/", []),
    (NATURE, "https://www.naturfoto.cz/", []),
    # ---------------------------------------------------------------- opinion, blogs
    (OPINION, "https://blog.idnes.cz/", []),
    (OPINION, "https://blog.aktualne.cz/", []),
    (OPINION, "https://blog.respekt.cz/", []),
    (OPINION, "https://blisty.cz/", ["https://blisty.cz/rss2.xml"]),
    (OPINION, "https://www.neviditelnypes.cz/", []),
    (OPINION, "https://neviditelnypes.lidovky.cz/", []),
    (OPINION, "https://www.casopisargument.cz/", []),
    (OPINION, "https://www.pritomnost.cz/", []),
    (OPINION, "https://www.revuepolitika.cz/", []),
    (OPINION, "https://www.institutvk.cz/", []),
    (OPINION, "https://www.cevro.cz/", []),
    (OPINION, "https://www.europeum.org/", []),
    (OPINION, "https://www.amo.cz/", []),
    (OPINION, "https://www.iir.cz/", []),
    (OPINION, "https://www.mezinarodni-politika.cz/", []),
    (OPINION, "https://www.notesfromposeidon.cz/", []),
    (OPINION, "https://www.manipulatori.cz/", ["https://manipulatori.cz/feed/"]),
    (OPINION, "https://www.demagog.cz/", []),
    (OPINION, "https://www.hlidacstatu.cz/", []),
    (OPINION, "https://www.rekonstrukcestatu.cz/", []),
    (OPINION, "https://www.transparency.cz/", []),
    (OPINION, "https://www.ipsos.cz/", []),
    (OPINION, "https://www.stem.cz/", []),
    (OPINION, "https://www.median.eu/", []),
    (OPINION, "https://www.pirati.cz/", []),
    (OPINION, "https://www.ods.cz/", []),
    (OPINION, "https://www.anobudelip.cz/", []),
    (OPINION, "https://www.starostove-nezavisli.cz/", []),
    (OPINION, "https://www.kdu.cz/", []),
    (OPINION, "https://www.top09.cz/", []),
    (OPINION, "https://www.socdem.cz/", []),
    (OPINION, "https://www.spd.cz/", []),
    (OPINION, "https://www.zeleni.cz/", []),
    (OPINION, "https://www.kscm.cz/", []),
    (OPINION, "https://www.stacilo.cz/", []),
    (OPINION, "https://www.svobodni.cz/", []),
    (OPINION, "https://www.ceskaskola.cz/", []),
    (OPINION, "https://www.alarm.cz/", []),
    (OPINION, "https://www.kosmas.cz/blog", []),
    (OPINION, "https://www.jansmid.cz/", []),
    (OPINION, "https://www.okoun.cz/", []),
    (OPINION, "https://www.pravyprostor.cz/", []),
    (OPINION, "https://www.konzervativnilisty.cz/", []),
    (OPINION, "https://www.ceska-pozice.cz/", []),
    (OPINION, "https://www.svobodaslova.cz/", []),
    (OPINION, "https://www.ceskadivadla.cz/", []),
    (OPINION, "https://www.denik.cz/nazory/", []),
    (OPINION, "https://www.novinky.cz/komentare", []),
    (OPINION, "https://www.respekt.cz/komentare", []),
    (OPINION, "https://www.martinvlach.cz/", []),
    (OPINION, "https://www.jirkakulhanek.cz/", []),
    (OPINION, "https://www.petrhonzejk.cz/", []),
    (OPINION, "https://www.janmachacek.cz/", []),
    (OPINION, "https://www.bloger.cz/", []),
    (OPINION, "https://www.blogspot.cz/", []),
    (OPINION, "https://www.ceskablogosfera.cz/", []),
    (OPINION, "https://www.blogosfera.cz/", []),
    (OPINION, "https://www.pavelkosatik.cz/", []),
    (OPINION, "https://www.jiripehe.cz/", []),
    (OPINION, "https://www.ondrejtrojan.cz/", []),
    (OPINION, "https://www.tomasjirsa.cz/", []),
    (OPINION, "https://www.michal-hornak.cz/", []),
    (OPINION, "https://www.vaclavcilek.cz/", []),
    (OPINION, "https://www.martinhala.cz/", []),
    (OPINION, "https://www.misantrop.info/", []),
    (OPINION, "https://www.bigbloger.cz/", []),
    # ---------------------------------------------------------------- media, marketing
    (MEDIA, "https://www.mediaguru.cz/", []),
    (MEDIA, "https://www.marketingovenoviny.cz/", []),
    (MEDIA, "https://www.strategie.cz/", []),
    (MEDIA, "https://mam.cz/", []),
    (MEDIA, "https://www.mediahub.cz/", []),
    (MEDIA, "https://www.parabola.cz/", []),
    (MEDIA, "https://www.mediar.cz/", ["https://www.mediar.cz/feed/"]),
    (MEDIA, "https://www.digizone.cz/", []),
    (MEDIA, "https://www.marketingjournal.cz/", []),
    (MEDIA, "https://www.mediasport.cz/", []),
    (MEDIA, "https://www.tyinternety.cz/", []),
    (MEDIA, "https://www.blog.seznam.cz/", []),
    (MEDIA, "https://www.akademiepodcastu.cz/", []),
    (MEDIA, "https://www.ceskatelevize.cz/vse-o-ct/", []),
    (MEDIA, "https://www.rrtv.cz/", []),
    (MEDIA, "https://www.ctu.cz/", []),
    (MEDIA, "https://www.unievydavatelu.cz/", []),
    (MEDIA, "https://www.syndikat-novinaru.cz/", []),
    (MEDIA, "https://www.nfnz.cz/", []),
    (MEDIA, "https://www.prwatch.cz/", []),
    (MEDIA, "https://www.mediablog.cz/", []),
    (MEDIA, "https://www.reklamni-noviny.cz/", []),
    (MEDIA, "https://www.adtrends.cz/", []),
    (MEDIA, "https://www.lupa.cz/", []),
    (MEDIA, "https://www.mediafax.cz/", []),
    # ---------------------------------------------------------------- government, institutions
    *[(GOV, u, []) for u in (
        "https://vlada.gov.cz/", "https://www.vlada.cz/", "https://hrad.cz/", "https://www.psp.cz/", "https://www.senat.cz/",
        "https://mzv.gov.cz/", "https://www.mvcr.cz/", "https://www.mfcr.cz/", "https://www.mpo.gov.cz/", "https://mmr.gov.cz/",
        "https://mze.gov.cz/", "https://www.mzp.gov.cz/", "https://www.mpsv.cz/", "https://md.gov.cz/", "https://msp.gov.cz/",
        "https://www.mo.gov.cz/", "https://www.army.cz/", "https://www.mkcr.cz/", "https://mzd.gov.cz/", "https://www.msmt.cz/",
        "https://www.policie.gov.cz/", "https://www.hzscr.cz/", "https://www.zachrannasluzba.cz/", "https://www.ochrance.cz/",
        "https://www.uohs.gov.cz/", "https://ctu.gov.cz/", "https://www.nukib.gov.cz/", "https://www.usoud.cz/",
        "https://www.nsoud.cz/", "https://www.nssoud.cz/", "https://verejnazaloba.cz/", "https://www.cssz.cz/",
        "https://www.financnisprava.gov.cz/", "https://www.celnisprava.cz/", "https://cuzk.gov.cz/", "https://sukl.gov.cz/",
        "https://szu.gov.cz/", "https://www.rrtv.cz/", "https://www.nku.cz/", "https://www.uoou.cz/", "https://www.eagri.cz/",
        "https://www.szif.cz/", "https://www.czechinvest.org/", "https://www.czechtrade.cz/", "https://www.mestska-policie.cz/",
        "https://www.praha.eu/", "https://www.kr-jihomoravsky.cz/", "https://www.kr-moravskoslezsky.cz/",
        "https://www.kr-stredocesky.cz/", "https://www.plzensky-kraj.cz/", "https://www.kraj-jihocesky.cz/",
        "https://www.kr-ustecky.cz/", "https://www.kraj-lbc.cz/", "https://www.kr-kralovehradecky.cz/",
        "https://www.pardubickykraj.cz/", "https://www.kr-vysocina.cz/", "https://www.olkraj.cz/", "https://www.kr-zlinsky.cz/",
        "https://www.kr-karlovarsky.cz/", "https://www.euroskop.cz/", "https://czech-republic.representation.ec.europa.eu/",
        "https://www.europarl.europa.eu/czechia/cs/", "https://www.ceskaposta.cz/", "https://www.cez.cz/",
        "https://www.chmi.cz/", "https://www.ups.gov.cz/", "https://www.uradprace.cz/", "https://www.portal.gov.cz/",
        "https://www.dia.gov.cz/", "https://www.mojedatovaschranka.cz/", "https://www.cnb.cz/", "https://www.czso.cz/",
    )],
    # ---------------------------------------------------------------- religion
    (RELIGION, "https://www.cirkev.cz/", []),
    (RELIGION, "https://www.christnet.cz/", []),
    (RELIGION, "https://www.e-cirkev.cz/", []),
    (RELIGION, "https://www.vira.cz/", []),
    (RELIGION, "https://www.katyd.cz/", []),
    (RELIGION, "https://www.katolik.cz/", []),
    (RELIGION, "https://www.evangnet.cz/", []),
    (RELIGION, "https://www.ccsh.cz/", []),
    (RELIGION, "https://www.apha.cz/", []),
    (RELIGION, "https://www.dominikani.cz/", []),
    (RELIGION, "https://www.jezuite.cz/", []),
    (RELIGION, "https://www.proglas.cz/", []),
    (RELIGION, "https://www.tvnoe.cz/", []),
    (RELIGION, "https://www.vaticannews.va/cs.html", []),
    (RELIGION, "https://www.kehilaprag.cz/", []),
    (RELIGION, "https://www.fzo.cz/", []),
    (RELIGION, "https://www.jewishmuseum.cz/", []),
    (RELIGION, "https://www.buddhismus.cz/", []),
    (RELIGION, "https://www.biblenet.cz/", []),
    (RELIGION, "https://www.krestanskenoviny.cz/", []),
    (RELIGION, "https://www.getsemany.cz/", []),
    (RELIGION, "https://www.svatyvojtech.cz/", []),
    (RELIGION, "https://www.charita.cz/", []),
    (RELIGION, "https://www.diakonie.cz/", []),
    (RELIGION, "https://www.adra.cz/", []),
    (RELIGION, "https://www.clovekvtisni.cz/", []),
    # ---------------------------------------------------------------- fun
    (FUN, "https://www.vtipy.cz/", []),
    (FUN, "https://www.kecy.cz/", []),
    (FUN, "https://www.loupak.cz/", []),
    (FUN, "https://www.ahaonline.cz/", []),
    (FUN, "https://www.prima-zoom.cz/", []),
    (FUN, "https://www.zoom.iprima.cz/", []),
    (FUN, "https://www.kaktus.cz/", []),
    (FUN, "https://www.vtipnik.cz/", []),
    (FUN, "https://www.pokec.cz/", []),
    (FUN, "https://www.idnes.cz/hry", []),
    (FUN, "https://www.letemsvetem.cz/", []),
    (FUN, "https://www.zajimavosti.cz/", []),
    (FUN, "https://www.zajimavosti-ze-sveta.cz/", []),
    (FUN, "https://www.0xdeadbeef.cz/", []),
    (FUN, "https://www.ctidoma.cz/", []),
    (FUN, "https://www.epochaplus.cz/", []),
    (FUN, "https://www.epochalnisvet.cz/", []),
    (FUN, "https://www.enigmaplus.cz/", []),
    (FUN, "https://www.21stoleti.cz/", []),
    (FUN, "https://www.tajemstvi.cz/", []),
    (FUN, "https://www.krimi-plus.cz/", []),
    (FUN, "https://www.lidé-a-země.cz/", []),
    (FUN, "https://www.lideazeme.cz/", []),
    (FUN, "https://www.nedelniblesk.cz/", []),
]

APPLE_GENRES = {
    1301: "Umění", 1321: "Byznys", 1303: "Komedie", 1304: "Vzdělávání", 1483: "Fikce", 1511: "Veřejná správa",
    1512: "Zdraví a fitness", 1487: "Historie", 1305: "Děti a rodina", 1502: "Volný čas", 1310: "Hudba",
    1489: "Zprávy", 1314: "Náboženství a spiritualita", 1533: "Věda", 1324: "Společnost a kultura",
    1545: "Sport", 1318: "Technologie", 1488: "True crime", 1309: "TV a film",
}
# Extra Czech search terms for podcasts (Apple search, Czech store).
PODCAST_TERMS = [
    "podcast", "rozhovor", "rozhovory", "zprávy", "politika", "ekonomika", "byznys", "investice", "peníze", "finance",
    "historie", "věda", "technologie", "zdraví", "psychologie", "vztahy", "sport", "fotbal", "hokej", "film",
    "seriály", "hudba", "knihy", "literatura", "pohádky", "děti", "rodičovství", "humor", "zábava", "krimi",
    "detektivka", "audiokniha", "čtení", "rozhlas", "Česko", "Praha", "Brno", "Ostrava", "cestování", "jídlo",
    "vaření", "víra", "filozofie", "školství", "vzdělávání", "marketing", "startup", "podnikání", "kariéra",
    "motivace", "meditace", "jóga", "běhání", "auto", "hry", "gaming", "IT", "programování", "kyberbezpečnost",
    "umělá inteligence", "příroda", "ekologie", "klima", "zahrada", "móda", "design", "architektura", "divadlo",
    "kultura", "komentář", "talkshow", "čeština", "jazyky", "angličtina", "mluvené slovo", "zpověď", "česky",
    "nevidomí", "postižení", "senioři", "ženy", "muži", "sex", "manželství", "šachy", "věda a výzkum", "medicína",
    "lékař", "právo", "advokát", "reality", "bydlení", "energie", "doprava", "letectví", "armáda", "bezpečnost",
    "Seznam Zprávy", "Deník N", "iROZHLAS", "Respekt", "Aktuálně", "Novinky", "Forbes", "CzechCrunch",
]

CZECH_CHARS = re.compile(r"[ěščřžýůúťďňĚŠČŘŽÝŮÚŤĎŇ]")
SLOVAK_CHARS = re.compile(r"[ľĺŕôäĽĹŔÔÄ]")
COMMENT_FEED = re.compile(r"(comment|komentar|komentář|diskuse)", re.I)

_print_lock = threading.Lock()


def say(*args):
    with _print_lock:
        print(*args, flush=True)


def get(url: str, **kw):
    return utils.safe_requests_get(url, timeout=TIMEOUT, allow_redirects=True, use_site_accounts=False, **kw)


def norm_url(url: str) -> str:
    try:
        p = urlsplit(url.strip())
    except ValueError:
        return url.strip()
    path = p.path.rstrip("/") or "/"
    host = (p.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return urlunsplit(("", host, path, p.query, "")).lower()


def clean_url(url: str) -> str:
    """``url`` with a lower-case scheme and host (Apple sometimes lists "Https://...")."""
    url = (url or "").strip()
    try:
        p = urlsplit(url)
    except ValueError:
        return url
    if not p.scheme:
        return url
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path, p.query, p.fragment))


def discover(home: str) -> list[str]:
    """Feed URLs advertised by a page (<link rel=alternate>), plus common feed paths."""
    found: list[str] = []
    try:
        r = get(home)
        if r.status_code < 400 and r.content:
            ctype = (r.headers.get("Content-Type") or "").lower()
            if "xml" in ctype or "rss" in ctype or "atom" in ctype:
                return [r.url]
            soup = BeautifulSoup(r.content, "html.parser")
            for link in soup.find_all("link", href=True):
                rel = " ".join(link.get("rel") or []).lower()
                typ = (link.get("type") or "").lower()
                if "alternate" in rel and ("rss" in typ or "atom" in typ):
                    found.append(urljoin(r.url, link["href"]))
            base = r.url
        else:
            base = home
    except Exception:
        base = home
    if not found:
        for path in ("feed/", "rss", "rss/", "rss.xml", "feed", "atom.xml", "?feed=rss2", "rss/clanky/", "index.xml"):
            found.append(urljoin(base, path))
    out, seen = [], set()
    for u in found:
        if u not in seen and not COMMENT_FEED.search(u):
            seen.add(u)
            out.append(u)
    return out[:20]


def entry_time(e) -> float:
    for key in ("published_parsed", "updated_parsed"):
        t = e.get(key)
        if t:
            try:
                return time.mktime(t)
            except (OverflowError, ValueError):
                pass
    return 0.0


def clean(text: str, limit: int = 220) -> str:
    text = BeautifulSoup(text or "", "html.parser").get_text(" ")
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def check_feed(url: str, *, require_czech: bool, max_age_days: int | None) -> dict | None:
    """Download and parse ``url``; return feed info when it is a valid (Czech) feed."""
    try:
        r = get(url)
    except Exception:
        return None
    if r.status_code >= 400 or not r.content:
        return None
    ctype = (r.headers.get("Content-Type") or "").lower()
    if "html" in ctype and b"<rss" not in r.content[:2000] and b"<feed" not in r.content[:2000]:
        return None
    f = feedparser.parse(r.content)
    if not f.entries or not (f.feed.get("title") or "").strip():
        return None
    if COMMENT_FEED.search(f.feed.get("title") or "") and "koment" in (f.feed.get("title") or "").lower()[:12]:
        return None
    lang = (f.feed.get("language") or "").lower()
    sample = " ".join([f.feed.get("title") or "", f.feed.get("subtitle") or ""] +
                      [e.get("title") or "" for e in f.entries[:15]])
    czech_hits = len(CZECH_CHARS.findall(sample))
    slovak_hits = len(SLOVAK_CHARS.findall(sample))
    if lang.startswith("cs") or lang.startswith("cz"):
        is_czech = slovak_hits <= czech_hits
    elif lang and not lang.startswith(("cs", "cz")):
        is_czech = False if require_czech else (czech_hits >= 3 and slovak_hits * 2 < czech_hits)
    else:
        is_czech = czech_hits >= 3 and slovak_hits * 2 < czech_hits
    if not is_czech:
        return None
    newest = max((entry_time(e) for e in f.entries), default=0.0)
    if max_age_days is not None and newest and newest < time.time() - max_age_days * 86400:
        return None
    is_podcast = any(
        (enc.get("type") or "").startswith(("audio", "video")) for e in f.entries[:10] for enc in e.get("enclosures", [])
    )
    return {
        "title": clean(f.feed.get("title"), 140),
        "url": clean_url(r.url if r.url and norm_url(r.url) != norm_url(url) and "rss" in r.url.lower() else url),
        "site": f.feed.get("link") or "",
        "description": clean(f.feed.get("subtitle") or f.feed.get("description") or "", 220),
        "podcast": bool(is_podcast),
        "updated": dt.datetime.fromtimestamp(newest).strftime("%Y-%m") if newest else "",
    }


# ------------------------------------------------------------------ podcast sources

def apple_podcast_ids() -> dict[int, str]:
    """{itunes id: category} from the Czech store charts and Czech search terms."""
    ids: dict[int, str] = {}
    for genre, name in APPLE_GENRES.items():
        try:
            r = get(f"https://itunes.apple.com/cz/rss/toppodcasts/limit=200/genre={genre}/json")
            for e in r.json().get("feed", {}).get("entry", []) or []:
                pid = int(e["id"]["attributes"]["im:id"])
                ids.setdefault(pid, name)
        except Exception as ex:
            say("apple chart failed", genre, ex)
    say("apple charts:", len(ids))
    return ids


def apple_search_feeds(term: str) -> list[tuple[str, str]]:
    try:
        r = get("https://itunes.apple.com/search", params={"media": "podcast", "term": term, "country": "cz", "limit": 200})
        out = []
        for it in r.json().get("results", []) or []:
            if it.get("feedUrl"):
                out.append((it["feedUrl"], it.get("primaryGenreName") or ""))
        return out
    except Exception:
        return []


APPLE_GENRE_NAMES_EN = {
    "Arts": "Umění", "Business": "Byznys", "Comedy": "Komedie", "Education": "Vzdělávání", "Fiction": "Fikce",
    "Government": "Veřejná správa", "Health & Fitness": "Zdraví a fitness", "History": "Historie",
    "Kids & Family": "Děti a rodina", "Leisure": "Volný čas", "Music": "Hudba", "News": "Zprávy",
    "Religion & Spirituality": "Náboženství a spiritualita", "Science": "Věda", "Society & Culture": "Společnost a kultura",
    "Sports": "Sport", "Technology": "Technologie", "True Crime": "True crime", "TV & Film": "TV a film",
}


def apple_lookup(ids: list[int]) -> list[tuple[str, int]]:
    out = []
    for i in range(0, len(ids), 150):
        chunk = ids[i:i + 150]
        try:
            r = get("https://itunes.apple.com/lookup", params={"id": ",".join(map(str, chunk)), "country": "cz"})
            for it in r.json().get("results", []) or []:
                if it.get("feedUrl"):
                    out.append((it["feedUrl"], int(it.get("collectionId") or it.get("trackId") or 0)))
        except Exception as ex:
            say("apple lookup failed", ex)
    return out


def rozhlas_podcasts() -> list[tuple[str, str]]:
    """(rss url, station name) of Czech Radio shows that have a podcast."""
    stations: dict[str, str] = {}
    try:
        r = get("https://api.mujrozhlas.cz/stations?page[limit]=200")
        for s in r.json().get("data", []):
            stations[s["id"]] = (s.get("attributes") or {}).get("shortTitle") or (s.get("attributes") or {}).get("title") or ""
    except Exception as ex:
        say("rozhlas stations failed", ex)
    out = []
    url = "https://api.mujrozhlas.cz/shows?page[limit]=100"
    while url:
        try:
            r = get(url)
            d = r.json()
        except Exception as ex:
            say("rozhlas shows failed", ex)
            break
        for s in d.get("data", []):
            a = s.get("attributes") or {}
            if not a.get("podcast"):
                continue
            st = ((s.get("relationships") or {}).get("stations") or {}).get("data") or []
            station = stations.get(st[0]["id"], "") if st else ""
            out.append((f"https://api.mujrozhlas.cz/rss/podcast/{s['id']}.rss", station))
        url = (d.get("links") or {}).get("next")
    say("rozhlas podcasts:", len(out))
    return out


# ------------------------------------------------------------------ main

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=24)
    ap.add_argument("--limit-sites", type=int, default=0)
    ap.add_argument("--no-podcasts", action="store_true")
    args = ap.parse_args()

    started = time.time()
    # candidates: url -> (category, require_czech, max_age_days, priority)
    candidates: dict[str, tuple] = {}

    def add(url, category, require_czech, max_age, prio):
        key = norm_url(url)
        if key not in candidates or candidates[key][4] > prio:
            candidates[key] = (url, category, require_czech, max_age, prio)

    sites = SITES[: args.limit_sites] if args.limit_sites else SITES
    with cf.ThreadPoolExecutor(args.workers) as ex:
        futs = {ex.submit(discover, home): (cat, home, extra) for cat, home, extra in sites}
        for fut in cf.as_completed(futs):
            cat, home, extra = futs[fut]
            for u in list(extra) + (fut.result() or []):
                add(u, cat, False, 548, 0)
    say("site candidates:", len(candidates), f"{time.time() - started:.0f}s")

    if not args.no_podcasts:
        for u, station in rozhlas_podcasts():
            add(u, "Podcasty – Český rozhlas" + (f" ({station})" if station else ""), False, None, 1)
        chart = apple_podcast_ids()
        for feed_url, pid in apple_lookup(list(chart)):
            add(feed_url, "Podcasty – " + chart.get(pid, "Ostatní"), True, 1095, 2)
        with cf.ThreadPoolExecutor(8) as ex:
            for res in ex.map(apple_search_feeds, PODCAST_TERMS):
                for feed_url, genre in res:
                    add(feed_url, "Podcasty – " + APPLE_GENRE_NAMES_EN.get(genre, "Ostatní"), True, 1095, 3)
        say("all candidates:", len(candidates), f"{time.time() - started:.0f}s")

    feeds: list[dict] = []
    seen_titles: set[tuple] = set()
    done = 0
    with cf.ThreadPoolExecutor(args.workers) as ex:
        futs = {ex.submit(check_feed, url, require_czech=req, max_age_days=age): (url, cat)
                for url, cat, req, age, _p in candidates.values()}
        for fut in cf.as_completed(futs):
            url, cat = futs[fut]
            done += 1
            if done % 200 == 0:
                say(f"checked {done}/{len(futs)}, valid {len(feeds)}, {time.time() - started:.0f}s")
            try:
                info = fut.result()
            except Exception:
                info = None
            if not info:
                continue
            key = (info["title"].lower(), (urlsplit(info["site"]).hostname or "").replace("www.", ""))
            if key in seen_titles or any(norm_url(f["url"]) == norm_url(info["url"]) for f in feeds[-50:]):
                continue
            seen_titles.add(key)
            info["category"] = cat if not (info["podcast"] and not cat.startswith("Podcasty")) else cat
            feeds.append(info)

    uniq: dict[str, dict] = {}
    for f in feeds:
        uniq.setdefault(norm_url(f["url"]), f)
    feeds = sorted(uniq.values(), key=lambda f: (f["category"], f["title"].lower()))
    os.makedirs(os.path.dirname(OUT_FILE), exist_ok=True)
    data = {
        "version": 1,
        "generated": dt.date.today().isoformat(),
        "language": "cs",
        "count": len(feeds),
        "feeds": feeds,
    }
    with open(OUT_FILE, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    cats: dict[str, int] = {}
    for f in feeds:
        cats[f["category"]] = cats.get(f["category"], 0) + 1
    say(f"wrote {len(feeds)} feeds to {OUT_FILE} in {time.time() - started:.0f}s")
    for c, n in sorted(cats.items()):
        say(f"  {n:5d}  {c}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
