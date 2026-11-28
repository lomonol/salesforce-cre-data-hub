// Fake Phase 3 data: 6 listing opportunities (3 Listing Signed) and 6 owner contacts (1 opted out).
List<Property__c> props = [SELECT Id, Street__c, City__c, Property_Type__c, Owner__c FROM Property__c
    WHERE APN__c LIKE 'TEST-%' AND (NOT APN__c LIKE 'TEST-P23%') AND (NOT APN__c LIKE 'TEST-FT1%') AND Owner__c != null
    AND City__c != null AND Property_Type__c != null ORDER BY APN__c LIMIT 12];
List<String> stages = new List<String>{'Listing Signed','Listing Signed','Listing Signed','Prospecting','Qualification','Under Contract'};
List<Opportunity> opps = new List<Opportunity>();
for (Integer i = 0; i < 6; i++) {
    opps.add(new Opportunity(Name = 'TEST P23 Opp ' + (i + 1), StageName = stages[i], CloseDate = Date.newInstance(2027, 3, 31),
        Amount = 100000 * (i + 1), Property__c = props[i].Id, AccountId = props[i].Owner__c));
}
insert opps;
List<Contact> people = new List<Contact>();
for (Integer i = 6; i < 12; i++) {
    people.add(new Contact(LastName = 'TEST P23 Owner ' + (i - 5), AccountId = props[i].Owner__c,
        Email = 'p23owner' + (i - 5) + '@owner.example', HasOptedOutOfEmail = (i == 11)));
}
insert people;
System.debug('RESULT ' + opps.size() + ' ' + people.size());
