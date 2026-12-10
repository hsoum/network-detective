# Réponses partielles de Yuba au questionnaire

Date : 10 décembre 2026.

Réponses fournies par Yuba dans la conversation, avec correction de l'orthographe et de la grammaire assistée par IA. Les idées ont été conservées ; le contenu technique n'a pas été validé. Ce fichier est incomplet et reste à compléter. La déclaration d'absence d'utilisation d'IA du questionnaire n'est pas signée.

## Q1.1

Normalement, on peut avoir neuf pannes. Notre outil doit déterminer s'il peut les trouver, avec des pénalités liées au retard, puis réussir à les réparer en choisissant le meilleur agent (*arm*) à utiliser. Il effectue ensuite 20 répétitions de tests de diagnostic pour un même incident afin de s'assurer que la réparation fonctionne. Sinon, une intervention humaine permet de réparer le problème trouvé.

## Q2.1

Nous avons une partie qui crée les pannes, puis une partie qui les identifie. Une autre décide quel agent (*arm*) choisir pour réparer au moindre coût. Enfin, une partie vérifie si notre solution fonctionne.

## Q3.1

Je pense que ce sont des travaux qui identifient la panne et la réparent, mais qui ne donnent pas de diagnostic après la réparation.

## Q4.1

Nous réalisons les expériences sur notre réseau NIKA et provoquons les pannes par injection de panne. Nous constatons un problème lorsqu'il y a une perte de paquets, que la connexion ralentit ou que l'utilisateur perd l'accès à Internet ou au serveur.

## Q5.1

Le dépôt s'appelle `network-detective` : https://github.com/hsoum/network-detective. Je ne sais pas si le professeur y a accès.

## Q6.1 — réponse partielle

Quand tu parles du seuil, je pense qu'il s'agit de l'agent E, plutôt que de A ou de B. Le coût de B peut être élevé, car le score est calculé non seulement à partir du temps de réparation, mais aussi à partir de plusieurs autres éléments.

## Questions restant à traiter

- Compléter Q6.1 avec les valeurs demandées.
- Q6.2 à Q6.8.
- Q7.1.
- Q8.1 à Q8.3.
- Q9.1.