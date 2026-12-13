import {execFileSync as run} from "node:child_process";
process.chdir(import.meta.dirname);
const {frame,overview}=await import("./bild.mjs");
const pages=[
 0,3,10,
 overview(1,"Vom Ticket zur Arbeitskopie",[
  ["paper","New run","Projekt wählen, Ticket laden und Optionen prüfen."],
  ["route","Orchestrator","Voraussetzungen prüfen und die Stufen starten."],
  ["folder","Arbeitskopie","Änderungen getrennt vom Zielprojekt bearbeiten."]],
  "Die Agenten laufen als lokale Prozesse auf dem eigenen Rechner."),
 overview(2,"Sechs Agenten mit getrennten Aufgaben",[
  ["route","Triage","Aufgabe einordnen und Aufwand einschätzen."],
  ["search","Researcher","Bei Bedarf Quellen im Netz recherchieren."],
  ["plan","Planner","Betroffene Teile und Arbeitsschritte festhalten."],
  ["test","Tester","Das erwartete Verhalten in Tests beschreiben."],
  ["code","Builder","Die Lösung in der Arbeitskopie umsetzen."],
  ["view","Reviewer","Code und protokollierte Schritte beurteilen."]],
  "Je nach Auftrag endet der Lauf bereits mit dem Plan oder den Tests."),
 20,
 overview(3,"Wie wird die Umsetzung geprüft?",[
  ["test","Vor dem Bau","Der neue Test muss am bisherigen Stand scheitern."],
  ["gate","Gate","Feste Regeln prüfen Tests und Änderungsstand."],
  ["view","Review","Ein eigener Agent bewertet die Qualität der Lösung."]],
  "Nach einem fehlgeschlagenen Gate kann der Builder begrenzt nachbessern."),
 34,37,38,
 overview(5,"Vom Prüfergebnis zur Übernahme",[
  ["view","Changes","Die Änderung mit dem Ticket vergleichen."],
  ["search","Dry run","Ziel und betroffene Dateien vorab prüfen."],
  ["pack","Apply","Den geprüften Stand ins Zielprojekt kopieren."]],
  "Über den Git-Commit entscheidest du selbst."),
 46
];
const files=pages.map((page,j)=>{
 const file="../build/fabrik/folie"+j+".pdf";
 run("rsvg-convert",["-f","pdf","-o",file],{input:typeof page==="number"?frame(page,5):page});
 return file;
});
run("pdfunite",[...files,"../dist/NATSForge-Softwarefabrik.pdf"]);
