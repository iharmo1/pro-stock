"""
Tests de non-régression StockPro.
Usage : USE_SQLITE=True python manage.py test
"""
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from approvisionnement.models import BonCommande, PropositionCommande
from approvisionnement.services import PlanificateurService
from core.models import Utilisateur
from magasin.models import Emplacement, Rayon, ZoneStockage
from mouvements.models import MouvementStock
from produits.models import (
    Fournisseur, LigneNomenclature, MatierePremiere, Nomenclature, ProduitFini, UnitesMesure,
)


@override_settings(STATICFILES_STORAGE='django.contrib.staticfiles.storage.StaticFilesStorage')
class StockProTestCase(TestCase):

    def setUp(self):
        self.admin = Utilisateur.objects.create_superuser('admin', password='Motdepasse!42')
        self.unite = UnitesMesure.objects.create(nom='Kilogramme', symbole='kg')
        self.fournisseur = Fournisseur.objects.create(nom='PharmaCorp')
        self.matiere = self.creer_matiere('API-001', stock_actuel=100, stock_maximum=500)
        self.produit = ProduitFini.objects.create(reference='PF-001', nom='Sirop', unite=self.unite)
        self.client.force_login(self.admin)

    def creer_matiere(self, reference, **champs):
        return MatierePremiere.objects.create(
            reference=reference, nom=f'Matière {reference}', unite=self.unite,
            fournisseur_principal=self.fournisseur, **champs,
        )

    def mouvement(self, type_mouvement, quantite):
        return MouvementStock.objects.create(
            matiere=self.matiere, type_mouvement=type_mouvement, quantite=Decimal(quantite),
        )


class ConnexionTests(StockProTestCase):

    def connexion(self, suite):
        self.client.logout()
        return self.client.post(
            f"{reverse('core:login')}?next={suite}",
            {'username': 'admin', 'password': 'Motdepasse!42'},
        )

    def test_next_externe_ignore(self):
        self.assertRedirects(
            self.connexion('https://exemple.org/'), reverse('dashboard:index'),
            fetch_redirect_response=False,
        )

    def test_next_interne_suivi(self):
        self.assertRedirects(self.connexion('/produits/'), '/produits/', fetch_redirect_response=False)

    def test_superutilisateur_accede_aux_utilisateurs(self):
        self.assertEqual(self.client.get(reverse('core:utilisateurs-liste')).status_code, 200)

    def test_recherche_matiere_exige_connexion(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse('produits:matiere-search')).status_code, 302)

    def test_consultant_en_lecture_seule(self):
        consultant = Utilisateur.objects.create_user('lecteur', role=Utilisateur.Role.CONSULTANT)
        self.client.force_login(consultant)
        self.assertEqual(self.client.get(reverse('produits:matiere-liste')).status_code, 200)
        self.client.post(reverse('produits:fournisseur-create'), {'nom': 'Interdit', 'pays': 'Maroc'})
        self.assertFalse(Fournisseur.objects.filter(nom='Interdit').exists())
        self.assertEqual(self.client.post(reverse('magasin:api-zone-create')).status_code, 403)
        self.assertRedirects(self.client.post(reverse('core:logout')), reverse('core:login'))


class PagesTests(StockProTestCase):

    def test_pages_de_formulaire(self):
        zone = ZoneStockage.objects.create(code='A', libelle='Zone A')
        bon = BonCommande.objects.create(
            matiere=self.matiere, fournisseur=self.fournisseur, quantite_commandee=5,
        )
        for url in (
            reverse('magasin:zone-creer'),
            reverse('magasin:zone-detail', args=[zone.pk]),
            reverse('magasin:rayon-creer'),
            reverse('magasin:emplacement-creer'),
            reverse('approvisionnement:commande-update', args=[bon.pk]),
            reverse('approvisionnement:simulateur-mrp'),
            reverse('dashboard:rapport-magasin-detail'),
            reverse('mouvements:liste') + '?date_debut=invalide',
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_code_emplacement_genere(self):
        zone = ZoneStockage.objects.create(code='A', libelle='Zone A')
        rayon = Rayon.objects.create(zone=zone, code='R1', libelle='Rayon 1')
        self.client.post(reverse('magasin:emplacement-creer'), {
            'rayon': rayon.pk, 'code': '', 'niveau': 1, 'colonne': 2,
            'statut': 'LIBRE', 'type_produit_autorise': 'TOUS',
        })
        self.assertEqual(Emplacement.objects.get().code, 'A-R1-N01-C02')


class MatiereTests(StockProTestCase):

    def test_creation_en_trois_etapes(self):
        self.assertEqual(self.client.get(reverse('produits:matiere-choisir-methode')).status_code, 200)
        self.client.post(reverse('produits:matiere-choisir-methode'), {'methode': 'POINT_COMMANDE'})
        self.assertRedirects(
            self.client.post(reverse('produits:matiere-create-info'), {
                'reference': 'EXC-042', 'nom': 'Lactose', 'categorie': 'EXCIPIENT',
                'unite': self.unite.pk, 'fournisseur_principal': self.fournisseur.pk,
                'prix_unitaire': '12.5', 'stock_actuel': '10', 'stock_minimum': '5',
                'stock_maximum': '50', 'stock_securite': '2', 'zone_stockage': 'SECHE', 'actif': 'on',
            }),
            reverse('produits:matiere-create-params'),
        )
        self.client.post(reverse('produits:matiere-create-params'), {
            'point_commande': '8', 'qec': '20', 'delai_livraison_jours': '7', 'stock_securite': '2',
        })
        matiere = MatierePremiere.objects.get(reference='EXC-042')
        self.assertEqual(matiere.unite, self.unite)
        self.assertEqual(matiere.prix_unitaire, Decimal('12.5'))
        self.assertEqual(matiere.point_commande, Decimal('8'))

    def test_suppression_desactive_si_historique(self):
        self.mouvement('ENTREE', 1)
        self.client.post(reverse('produits:matiere-delete', args=[self.matiere.pk]))
        self.matiere.refresh_from_db()
        self.assertFalse(self.matiere.actif)

    def test_suppression_sans_historique(self):
        self.client.post(reverse('produits:produit-fini-delete', args=[self.produit.pk]))
        self.assertFalse(ProduitFini.objects.exists())

    def test_suppression_nomenclature(self):
        nomenclature = Nomenclature.objects.create(produit_fini=self.produit)
        ligne = LigneNomenclature.objects.create(
            nomenclature=nomenclature, matiere=self.matiere, quantite_par_unite=1,
        )
        for nom, objet in (('nomenclature-ligne-delete', ligne), ('nomenclature-delete', nomenclature)):
            url = reverse(f'produits:{nom}', args=[objet.pk])
            self.assertEqual(self.client.get(url).status_code, 200)
            self.assertEqual(self.client.post(url).status_code, 302)
        self.assertFalse(Nomenclature.objects.exists())


class MouvementTests(StockProTestCase):

    def test_etat_du_stock_suit_le_stock_reel(self):
        self.mouvement('ENTREE', 50)
        self.mouvement('AJUSTEMENT', 120)
        self.mouvement('TRANSFERT', 20)
        self.matiere.refresh_from_db()
        self.assertEqual(self.matiere.stock_actuel, 100)

        donnees = self.client.get(reverse('mouvements:api-etat-stock')).json()['stock'][0]
        self.assertEqual(donnees['stock_actuel'], 100)
        self.assertEqual(donnees['stock_max'], 500)
        etat = self.client.get(reverse('mouvements:etat-stock')).context['stock_data'][0]
        self.assertEqual(etat['stock_actuel'], 100)

    def test_stock_negatif_refuse(self):
        with self.assertRaises(ValidationError):
            self.mouvement('TRANSFERT', 101)
        self.matiere.refresh_from_db()
        self.assertEqual(self.matiere.stock_actuel, 100)
        self.assertFalse(MouvementStock.objects.exists())

    def test_ajustement_a_zero(self):
        self.client.post(reverse('mouvements:create'), {
            'type_stock': 'MP', 'matiere': self.matiere.pk, 'type_mouvement': 'AJUSTEMENT',
            'quantite': '0', 'quantite_avant': '0',
        })
        self.matiere.refresh_from_db()
        self.assertEqual(self.matiere.stock_actuel, 0)

    def test_export_contient_le_nom_de_la_matiere(self):
        self.mouvement('ENTREE', 1)
        reponse = self.client.get(reverse('mouvements:liste') + '?export=csv')
        self.assertIn(self.matiere.nom, reponse.content.decode())


class PlanificateurTests(StockProTestCase):

    def commander(self, matiere, statut, jours, quantite=10):
        bon = BonCommande.objects.create(
            matiere=matiere, fournisseur=self.fournisseur, quantite_commandee=quantite, statut=statut,
        )
        BonCommande.objects.filter(pk=bon.pk).update(date_creation=timezone.now() - timedelta(days=jours))

    def lancer(self):
        resultats = PlanificateurService.run_planificateur()
        self.assertEqual(resultats['errors'], [])
        return dict(PropositionCommande.objects.values_list('matiere__reference', 'quantite_proposee'))

    def test_recompletement_deduit_les_commandes_en_cours(self):
        self.matiere.delete()
        m = self.creer_matiere(
            'REC-1', methode_approvisionnement='RECOMPLETEMENT', stock_actuel=100, stock_maximum=500,
        )
        self.commander(m, 'ENVOYE', jours=20, quantite=150)
        self.assertEqual(self.lancer(), {'REC-1': 250})

    def test_reappro_fixe_respecte_la_periode(self):
        self.matiere.delete()
        for reference, jours in (('FIX-1', 20), ('FIX-2', 40)):
            m = self.creer_matiere(
                reference, methode_approvisionnement='REAPPRO_FIXE', qec=30, periode_reappro_jours=30,
            )
            self.commander(m, 'RECU', jours=jours)
        self.assertEqual(self.lancer(), {'FIX-2': 30})
