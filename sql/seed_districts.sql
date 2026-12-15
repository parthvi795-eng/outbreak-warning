USE outbreak_ews;

INSERT INTO districts (name, short_name, grid_row, grid_col) VALUES
('Kutch','Kutch',1,0),('Banaskantha','Banask.',0,3),('Patan','Patan',1,2),
('Mehsana','Mehsana',1,3),('Sabarkantha','Sabark.',0,4),('Aravalli','Aravalli',1,4),
('Gandhinagar','Gandhi.',2,3),('Ahmedabad','Ahmed.',3,3),('Morbi','Morbi',2,1),
('Surendranagar','Surend.',3,2),('Rajkot','Rajkot',4,1),('Jamnagar','Jamnag.',3,0),
('Devbhumi Dwarka','Dwarka',4,0),('Porbandar','Porband.',5,0),('Junagadh','Junag.',5,1),
('Gir Somnath','Gir Som.',6,1),('Amreli','Amreli',5,2),('Bhavnagar','Bhavn.',5,3),
('Botad','Botad',4,2),('Kheda','Kheda',3,4),('Anand','Anand',4,4),
('Mahisagar','Mahis.',2,5),('Panchmahal','Panchm.',3,5),('Dahod','Dahod',2,6),
('Chhota Udaipur','Ch. Udai.',4,5),('Vadodara','Vadod.',5,4),('Bharuch','Bharuch',6,3),
('Narmada','Narmada',6,4),('Surat','Surat',7,4),('Tapi','Tapi',7,5),
('Dang','Dang',8,5),('Navsari','Navsari',8,4),('Valsad','Valsad',9,4);

-- placeholder thresholds (the old 20 / 45 rules); replaced by data-driven values in Phase 5
INSERT INTO risk_thresholds (district_id, disease, medium_min, high_min)
SELECT id, 'dengue', 20, 45 FROM districts;
INSERT INTO risk_thresholds (district_id, disease, medium_min, high_min)
SELECT id, 'malaria', 10, 25 FROM districts;